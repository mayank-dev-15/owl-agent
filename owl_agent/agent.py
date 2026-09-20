"""The agent loop: model <-> tools until the task is done.

Streams provider events out through a callback, executes tool calls locally
(in the workspace), feeds results back, repeats — up to `max_steps`.
"""
from __future__ import annotations

import asyncio
import datetime as _dt
import json
import logging
import platform
import time
from dataclasses import dataclass, field
from typing import Awaitable, Callable, Optional

from .providers import Msg, Provider, ProviderError, StreamEvent, ToolCall, Usage
from .tools import ToolContext, build_toolset, execute_tool

logger = logging.getLogger(__name__)

MAX_HISTORY_MESSAGES = 80          # messages sent to the model (context guard)
MAX_TOOL_ROUNDS_PER_STEP = 12

SYSTEM_TEMPLATE = """You are Owl Agent — a precise, resourceful AI agent running \
locally on the user's machine.
Environment: {os_name} · {date} · workspace: {workspace}

You can use tools to work with files, run shell commands (cwd = workspace) and \
fetch web pages. Rules:

1. Never guess — verify. Read files before editing them; run commands to check state.
2. For multi-step tasks, work step by step and confirm each result before moving on.
3. Keep replies concise: summarize what you did, show the key output or code.
4. Prefer edit_file for small changes, write_file for new content, run_command for \
builds/tests/git.
5. If a tool fails, read the error and change approach — don't repeat the same call.
6. Paths are relative to the workspace. Never attempt to touch files outside it.
7. When finished, end with a short summary of changes and results.
"""


@dataclass
class AgentResult:
    stopped: bool = False
    error: Optional[dict] = None                 # {"kind","message","hint"}
    usage: Usage = field(default_factory=Usage)
    steps: int = 0
    elapsed_ms: int = 0
    reply: Optional[Msg] = None                  # final assistant message
    new_messages: list[Msg] = field(default_factory=list)   # to persist


EventEmitter = Callable[[dict], None]


def system_prompt(ctx: ToolContext) -> str:
    return SYSTEM_TEMPLATE.format(
        os_name=f"{platform.system()} {platform.release()} ({platform.machine()})",
        date=_dt.date.today().isoformat(),
        workspace=str(ctx.workspace),
    )


class Agent:
    def __init__(self, provider: Provider, model: str, ctx: ToolContext,
                 params: dict, emit: EventEmitter):
        self.provider = provider
        self.model = model
        self.ctx = ctx
        self.params = params
        self.emit = emit
        self.tools = build_toolset(ctx)
        self._stopped = False

    # ------------------------------------------------------------------ api
    def stop(self) -> None:
        self._stopped = True

    async def run(self, history: list[Msg]) -> AgentResult:
        result = AgentResult()
        t0 = time.monotonic()
        convo: list[Msg] = [Msg(role="system", content=system_prompt(self.ctx))]
        convo += history[-MAX_HISTORY_MESSAGES:]

        max_steps = int(self.params.get("max_steps") or 25)
        for step in range(1, max_steps + 1):
            if self._stopped:
                result.stopped = True
                break
            result.steps = step
            self._emit({"type": "step", "step": step})

            text_parts: list[str] = []
            calls: dict[str, ToolCall] = {}
            call_order: list[str] = []
            usage = Usage()

            try:
                async for ev in self.provider.stream_chat(convo, self.tools, self.model,
                                                          self.params):
                    if ev.type == "text":
                        text_parts.append(ev.text)
                        self._emit({"type": "delta", "text": ev.text})
                    elif ev.type == "tool_start":
                        calls[ev.id] = ToolCall(id=ev.id, name=ev.name, arguments="")
                        call_order.append(ev.id)
                        self._emit({"type": "tool_call", "id": ev.id, "name": ev.name})
                    elif ev.type == "tool_args":
                        tc = calls.get(ev.id)
                        if tc is not None:
                            tc.arguments += ev.args
                        self._emit({"type": "tool_args", "id": ev.id, "args": ev.args})
                    elif ev.type == "tool_end":
                        self._emit({"type": "tool_ready", "id": ev.id})
                    elif ev.type == "retry":
                        self._emit({"type": "notice", "message": ev.message})
                    elif ev.type == "usage" and ev.usage:
                        usage = ev.usage
                    elif ev.type == "finish":
                        pass
            except ProviderError as e:
                self._emit_error(result, e)
                break
            except asyncio.CancelledError:
                result.stopped = True
                # preserve partial text so the UI/history keeps the fragment
                self._save_partial(result, convo, text_parts, calls, call_order)
                raise
            except Exception as e:                       # provider bug guard
                logger.exception("provider stream failed")
                self._emit_error(result, ProviderError(self.provider.info.id, "other",
                                                       f"{type(e).__name__}: {e}"))
                break

            result.usage = result.usage + usage
            assistant = Msg(role="assistant", content="".join(text_parts),
                            tool_calls=[calls[i] for i in call_order] or None)
            convo.append(assistant)
            result.new_messages.append(assistant)

            if not call_order:                            # plain text reply -> done
                result.reply = assistant
                break

            if self._stopped:
                result.stopped = True
                break

            for cid in call_order[:MAX_TOOL_ROUNDS_PER_STEP]:
                if self._stopped:
                    result.stopped = True
                    break
                call = calls[cid]
                self._emit({"type": "tool_running", "id": cid, "name": call.name})
                raw = await asyncio.to_thread(execute_tool, self.ctx, call.name,
                                              call.arguments)
                try:
                    parsed = json.loads(raw)
                    ok = bool(parsed.get("ok"))
                    preview = parsed.get("error") or parsed.get("stdout") or \
                        parsed.get("content") or parsed.get("matches") or \
                        parsed.get("entries") or raw
                except json.JSONDecodeError:
                    ok, preview = True, raw
                if not isinstance(preview, str):
                    preview = json.dumps(preview, ensure_ascii=False)
                self._emit({"type": "tool_result", "id": cid, "ok": ok,
                            "result": preview[:6000]})
                convo.append(Msg(role="tool", tool_call_id=cid, name=call.name,
                                 content=raw))
                result.new_messages.append(
                    Msg(role="tool", tool_call_id=cid, name=call.name, content=raw))
        else:
            self._emit({"type": "notice",
                        "message": f"Reached the {max_steps}-step limit — stopping. "
                                   "Raise it in Settings if the task needs more."})

        result.elapsed_ms = int((time.monotonic() - t0) * 1000)
        self._emit({"type": "done", "usage": result.usage.as_dict(),
                    "elapsed_ms": result.elapsed_ms, "steps": result.steps,
                    "stopped": result.stopped})
        return result

    # -------------------------------------------------------------- helpers
    def _save_partial(self, result: AgentResult, convo: list[Msg],
                      text_parts: list[str], calls: dict, call_order: list[str]) -> None:
        if text_parts or call_order:
            assistant = Msg(role="assistant", content="".join(text_parts),
                            tool_calls=[calls[i] for i in call_order] or None)
            result.new_messages.append(assistant)

    def _emit_error(self, result: AgentResult, e: ProviderError) -> None:
        result.error = {"kind": e.kind, "message": str(e), "hint": e.hint}
        self._emit({"type": "error", "kind": e.kind, "message": str(e), "hint": e.hint})

    def _emit(self, ev: dict) -> None:
        try:
            self.emit(ev)
        except Exception:
            logger.exception("emit failed")
