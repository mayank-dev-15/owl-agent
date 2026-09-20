"""Local web server: REST + SSE API and the bundled single-page UI."""
from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, HTTPException
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import __version__
from .agent import Agent
from .config import Config, SESSIONS_DIR, load_config, save_config
from .providers import Msg, ProviderError, ToolCall, all_infos, create_provider
from .providers.base import ImageRef
from .providers.mock import MockProvider
from .session import SessionStore, title_from
from .tools import ToolContext, execute_tool

logger = logging.getLogger(__name__)
WEB_DIR = Path(__file__).parent / "web"


# ---------------------------------------------------------------- request DTOs
class ChatBody(BaseModel):
    session_id: Optional[str] = None
    message: str = ""
    images: list[dict] = Field(default_factory=list)   # [{media_type, data}]


class ConfigBody(BaseModel):
    provider: Optional[str] = None
    model: Optional[str] = None
    params: Optional[dict] = None
    tools: Optional[dict] = None
    workspace: Optional[str] = None


class KeyBody(BaseModel):
    key: str = ""


class SessionPatch(BaseModel):
    title: Optional[str] = None


def create_app(config: Optional[Config] = None, workspace: Optional[str] = None) -> FastAPI:
    cfg = config or load_config()
    ws_root = Path(workspace or cfg.workspace or Path.cwd()).expanduser().resolve()
    cfg.workspace = str(ws_root)
    store = SessionStore(SESSIONS_DIR)
    runs: dict[str, asyncio.Task] = {}
    aborts: dict[str, Agent] = {}

    app = FastAPI(title="owl-agent", version=__version__, docs_url=None, redoc_url=None)

    # ------------------------------------------------------------- helpers
    def tool_ctx() -> ToolContext:
        return ToolContext(workspace=ws_root, allow_shell=cfg.tools.allow_shell,
                           allow_web=cfg.tools.enable_web,
                           shell_timeout=cfg.tools.shell_timeout)

    def make_provider(pid: str, script: list[dict] | None = None):
        info = {p["id"]: p for p in all_infos()}.get(pid)
        if info is None:
            raise ProviderError(pid, "other", f"Unknown provider '{pid}'")
        if info["requires_key"]:
            key = cfg.get_key(pid)
            if not key:
                raise ProviderError(pid, "auth",
                                    f"No API key set for {info['name']}.")
            return create_provider(pid, api_key=key)
        return create_provider(pid, script=script)

    def sse(obj: dict) -> str:
        return f"data: {json.dumps(obj, ensure_ascii=False)}\n\n"

    # ---------------------------------------------------------------- core
    @app.get("/api/health")
    async def health():
        return {"ok": True, "version": __version__, "workspace": str(ws_root)}

    @app.get("/api/providers")
    async def providers():
        out = []
        for p in all_infos():
            out.append({**p, "has_key": cfg.has_key(p["id"])})
        return {"providers": out, "active": cfg.provider, "model": cfg.model}

    @app.get("/api/config")
    async def get_config():
        return {
            "provider": cfg.provider, "model": cfg.model or _default_model(cfg.provider),
            "params": cfg.params.model_dump(), "tools": cfg.tools.model_dump(),
            "workspace": str(ws_root),
            "keys": {pid: {"set": cfg.has_key(pid),
                           "masked": cfg.mask(cfg.get_key(pid))} for pid in
                     [p["id"] for p in all_infos()]},
        }

    @app.post("/api/config")
    async def set_config(body: ConfigBody):
        if body.provider:
            if body.provider not in {p["id"] for p in all_infos()}:
                raise HTTPException(400, f"Unknown provider '{body.provider}'")
            cfg.provider = body.provider
            if not body.model and not cfg.model:
                cfg.model = _default_model(cfg.provider)
        if body.model is not None:
            cfg.model = body.model.strip()
        if body.params:
            try:
                cfg.params = cfg.params.model_copy(
                    update={k: v for k, v in body.params.items() if v is not None})
            except Exception:
                raise HTTPException(400, "Invalid params")
        if body.tools:
            try:
                cfg.tools = cfg.tools.model_copy(
                    update={k: v for k, v in body.tools.items() if v is not None})
            except Exception:
                raise HTTPException(400, "Invalid tool settings")
        save_config(cfg)
        return {"ok": True, "provider": cfg.provider, "model": cfg.model}

    def _default_model(pid: str) -> str:
        return {p["id"]: p["default_model"] for p in all_infos()}.get(pid, "")

    # ---------------------------------------------------------------- keys
    @app.post("/api/keys/{pid}")
    async def set_key(pid: str, body: KeyBody):
        if pid not in {p["id"] for p in all_infos()}:
            raise HTTPException(404, "Unknown provider")
        if not body.key.strip():
            raise HTTPException(400, "Empty key")
        cfg.set_key(pid, body.key)
        save_config(cfg)
        return {"ok": True, "masked": cfg.mask(cfg.get_key(pid))}

    @app.delete("/api/keys/{pid}")
    async def del_key(pid: str):
        cfg.set_key(pid, "")
        save_config(cfg)
        return {"ok": True}

    @app.post("/api/keys/{pid}/test")
    async def test_key(pid: str):
        try:
            prov = make_provider(pid)
        except ProviderError as e:
            return JSONResponse({"ok": False, "message": str(e), "hint": e.hint},
                                status_code=200)
        try:
            res = await prov.check_connection()
            return res
        finally:
            await prov.close()

    # -------------------------------------------------------------- models
    @app.get("/api/models/{pid}")
    async def list_models(pid: str):
        try:
            prov = make_provider(pid)
        except ProviderError as e:
            return {"ok": False, "message": str(e), "hint": e.hint, "models": []}
        try:
            models = await prov.list_models()
            return {"ok": True, "models": models}
        except ProviderError as e:
            return {"ok": False, "message": str(e), "hint": e.hint, "models": []}
        finally:
            await prov.close()

    # ------------------------------------------------------------ sessions
    @app.get("/api/sessions")
    async def sessions():
        return {"sessions": store.list_meta()}

    @app.post("/api/sessions")
    async def new_session():
        s = store.new(provider=cfg.provider, model=cfg.model)
        return s.meta()

    @app.get("/api/sessions/{sid}")
    async def get_session(sid: str):
        s = store.load(sid)
        if not s:
            raise HTTPException(404, "No such session")
        return s.model_dump()

    @app.patch("/api/sessions/{sid}")
    async def patch_session(sid: str, body: SessionPatch):
        s = store.load(sid)
        if not s:
            raise HTTPException(404, "No such session")
        if body.title is not None:
            s.title = body.title.strip()[:120] or s.title
        store.save(s)
        return s.meta()

    @app.delete("/api/sessions/{sid}")
    async def delete_session(sid: str):
        runs.get(sid) and runs[sid].cancel()
        return {"ok": store.delete(sid)}

    @app.post("/api/stop/{sid}")
    async def stop_session(sid: str):
        agent = aborts.get(sid)
        task = runs.get(sid)
        if agent:
            agent.stop()
        if task:
            task.cancel()
        return {"ok": bool(agent or task)}

    # ---------------------------------------------------------------- chat
    @app.post("/api/chat")
    async def chat(body: ChatBody):
        if not body.message.strip() and not body.images:
            raise HTTPException(400, "Empty message")
        if body.session_id and body.session_id in runs and not runs[body.session_id].done():
            raise HTTPException(409, "A run is already active in this session")

        session = store.load(body.session_id) if body.session_id else None
        if session is None:
            session = store.new(provider=cfg.provider, model=cfg.model)
        session.provider, session.model = cfg.provider, cfg.model

        images = []
        for im in body.images[:4]:
            try:
                images.append(ImageRef(media_type=str(im.get("media_type", "image/png")),
                                       data=str(im.get("data", ""))))
            except Exception:
                continue
        user_msg = Msg(role="user", content=body.message.strip(), images=images or None)
        session.messages.append(user_msg)
        if session.title == "New chat":
            session.title = title_from(body.message)
        store.save(session)

        q: asyncio.Queue = asyncio.Queue()

        def emit(ev: dict) -> None:
            q.put_nowait(ev)

        try:
            provider = make_provider(cfg.provider)
        except ProviderError as e:
            err = e
            async def fail_gen():
                yield sse({"type": "meta", "session": session.meta()})
                yield sse({"type": "error", "kind": err.kind,
                           "message": str(err), "hint": err.hint})
            return StreamingResponse(fail_gen(), media_type="text/event-stream",
                                     headers=_sse_headers())

        if isinstance(provider, MockProvider):
            provider.script = []   # default demo behaviour per turn

        agent = Agent(provider, cfg.model or _default_model(cfg.provider),
                      tool_ctx(), cfg.params.model_dump(), emit)
        aborts[session.id] = agent

        async def runner():
            try:
                result = await agent.run(session.messages)
                if result.new_messages:
                    session.messages.extend(result.new_messages)
                store.save(session)
            except asyncio.CancelledError:
                store.save(session)
                q.put_nowait({"type": "done", "usage": {"prompt": 0, "completion": 0},
                              "elapsed_ms": 0, "steps": 0, "stopped": True})
            finally:
                await provider.close()
                runs.pop(session.id, None)
                aborts.pop(session.id, None)

        runs[session.id] = asyncio.create_task(runner())

        async def gen():
            try:
                yield sse({"type": "meta", "session": session.meta()})
                while True:
                    ev = await q.get()
                    yield sse(ev)
                    if ev.get("type") in ("done", "error"):
                        break
            finally:
                # client disconnected -> stop the run if it's still going
                task = runs.get(session.id)
                if task and not task.done():
                    agent.stop()
                    task.cancel()

        return StreamingResponse(gen(), media_type="text/event-stream",
                                 headers=_sse_headers())

    def _sse_headers() -> dict:
        return {"Cache-Control": "no-cache", "Connection": "keep-alive",
                "X-Accel-Buffering": "no"}

    # ---------------------------------------------------------- misc tools
    @app.post("/api/exec")
    async def direct_exec(payload: dict):
        """Run a single tool directly (used by the UI's scratchpad)."""
        name = str(payload.get("name", ""))
        args = json.dumps(payload.get("args", {}))
        raw = await asyncio.to_thread(execute_tool, tool_ctx(), name, args)
        return JSONResponse(json.loads(raw))

    # ---------------------------------------------------------------- static
    app.mount("/", StaticFiles(directory=str(WEB_DIR), html=True), name="web")
    return app


def main(host: str = "127.0.0.1", port: int = 8737, workspace: Optional[str] = None) -> None:
    import uvicorn
    app = create_app(workspace=workspace)
    uvicorn.run(app, host=host, port=port, log_level="warning")


if __name__ == "__main__":
    main()
