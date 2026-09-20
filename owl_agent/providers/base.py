"""Provider abstraction: normalized messages, streaming events and errors.

Every provider (OpenAI, Anthropic, Gemini, OpenRouter, Groq, Ollama, …)
converts to/from this normal form so the agent loop and UI stay
provider-agnostic.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import AsyncIterator, Optional

import httpx
from pydantic import BaseModel

# A single httpx client per provider instance; created lazily so tests can inject.
HTTP_TIMEOUT = httpx.Timeout(connect=15.0, read=600.0, write=60.0, pool=60.0)


# --------------------------------------------------------------------- models
class ImageRef(BaseModel):
    media_type: str = "image/png"   # mime type
    data: str                       # raw base64 (no data: prefix)


class ToolCall(BaseModel):
    id: str
    name: str
    arguments: str = "{}"           # JSON string, as returned by the model


class Msg(BaseModel):
    """A normalized conversation message."""
    role: str                                       # system|user|assistant|tool
    content: str = ""
    tool_calls: Optional[list[ToolCall]] = None     # assistant messages
    tool_call_id: Optional[str] = None              # tool result messages
    name: Optional[str] = None                      # tool result: tool name
    images: Optional[list[ImageRef]] = None         # user messages


@dataclass
class Usage:
    prompt_tokens: int = 0
    completion_tokens: int = 0

    def __add__(self, other: "Usage") -> "Usage":
        return Usage(self.prompt_tokens + other.prompt_tokens,
                     self.completion_tokens + other.completion_tokens)

    def as_dict(self) -> dict:
        return {"prompt": self.prompt_tokens, "completion": self.completion_tokens}


# -------------------------------------------------------------------- events
@dataclass
class StreamEvent:
    type: str                       # text|tool_start|tool_args|tool_end|finish|usage|retry
    text: str = ""
    id: str = ""                    # tool call id
    name: str = ""                  # tool name
    args: str = ""                  # tool argument JSON fragment
    reason: str = ""                # finish reason: stop|tool_calls|length
    usage: Optional[Usage] = None
    message: str = ""               # for retry notices


# --------------------------------------------------------------------- errors
class ProviderError(Exception):
    """Rich, user-presentable provider/API error."""

    def __init__(self, provider: str, kind: str, message: str, status: int = 0):
        self.provider, self.kind, self.status = provider, kind, status
        super().__init__(message)

    @property
    def message(self) -> str:
        return str(self)

    @property
    def hint(self) -> str:
        return {
            "auth": "Your API key looks missing or invalid — update it in Settings.",
            "rate_limit": "Rate limited by the provider. Wait a moment or lower request size.",
            "payment": "Billing/credit issue on the provider account.",
            "not_found": "Model not found for this provider — check the model id.",
            "bad_request": "The provider rejected the request (model may not support tools/images).",
            "network": "Could not reach the provider endpoint. Check your connection or base URL.",
            "timeout": "The provider took too long to respond.",
            "server": "The provider had an internal error. Retry shortly.",
        }.get(self.kind, "")

    @classmethod
    def from_status(cls, provider: str, status: int, message: str) -> "ProviderError":
        kind = {
            400: "bad_request", 401: "auth", 403: "auth", 404: "not_found",
            402: "payment", 413: "bad_request", 422: "bad_request",
            429: "rate_limit",
        }.get(status, "server" if status >= 500 else "other")
        return cls(provider, kind, message, status)


RETRYABLE = {"rate_limit", "server", "network", "timeout"}


# ------------------------------------------------------------------- provider
@dataclass
class ProviderInfo:
    id: str
    name: str
    default_model: str = ""
    models_hint: list[str] = field(default_factory=list)
    requires_key: bool = True
    local: bool = False             # runs on the user's machine (no cloud)
    key_url: str = ""               # where to get a key
    docs_url: str = ""


class Provider(ABC):
    info: ProviderInfo

    def __init__(self, api_key: str = "", base_url: str = "", client: httpx.AsyncClient | None = None):
        self.api_key = api_key
        self.base_url = (base_url or self.default_base_url()).rstrip("/")
        self._client = client
        self._owns_client = client is None
        if getattr(self, "info", None) is None:
            # fallback; registry replaces this with full metadata
            self.info = ProviderInfo(id=self.__class__.__name__.lower().replace("provider", ""),
                                     name=self.__class__.__name__)

    @property
    def client(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(timeout=HTTP_TIMEOUT)
        return self._client

    def default_base_url(self) -> str:
        return ""

    def auth_headers(self) -> dict:
        return {}

    # ------------------------------------------------------------------ api
    @abstractmethod
    def stream_chat(self, messages: list[Msg], tools: list[dict], model: str,
                    params: dict) -> AsyncIterator[StreamEvent]:
        """Yield StreamEvents for one model turn."""

    async def list_models(self) -> list[str]:
        raise ProviderError(self.info.id, "other", "Model listing not supported for this provider.")

    async def check_connection(self) -> dict:
        try:
            models = await self.list_models()
            return {"ok": True, "models": len(models)}
        except ProviderError as e:
            return {"ok": False, "kind": e.kind, "message": str(e), "hint": e.hint}

    # -------------------------------------------------------------- helpers
    async def close(self) -> None:
        if self._client is not None and self._owns_client:
            await self._client.aclose()
            self._client = None

    def _error_from_body(self, status: int, body: str) -> ProviderError:
        """Map an HTTP error response body to a ProviderError (override per provider)."""
        message = body
        try:
            import json as _json
            data = _json.loads(body)
            if isinstance(data, dict):
                err = data.get("error")
                if isinstance(err, dict) and err.get("message"):
                    message = str(err["message"])
                elif isinstance(err, str):
                    message = err
                elif data.get("message"):
                    message = str(data["message"])
        except Exception:
            pass
        return ProviderError.from_status(self.info.id, status, message[:500])

    async def open_stream(self, url: str, headers: dict, payload: dict,
                          emit=None, max_attempts: int = 3) -> httpx.Response:
        """POST a streaming request with retries for transient failures.

        Retries happen only *before* any byte is consumed. `emit` receives a
        StreamEvent(type="retry") between attempts so the UI can show progress.
        """
        import asyncio
        import random

        attempt = 0
        while True:
            attempt += 1
            try:
                req = self.client.build_request("POST", url, headers=headers, json=payload)
                resp = await self.client.send(req, stream=True)
                if resp.status_code >= 400:
                    body = (await resp.aread()).decode("utf-8", "replace")[:4000]
                    await resp.aclose()
                    err = self._error_from_body(resp.status_code, body)
                    if err.kind in RETRYABLE and attempt < max_attempts:
                        if emit:
                            emit(StreamEvent(type="retry", message=f"{err.message[:120]} — retrying ({attempt}/{max_attempts - 1})…"))
                        await asyncio.sleep(min(8.0, 0.8 * 2 ** attempt) + random.random() * 0.5)
                        continue
                    raise err
                return resp
            except (httpx.TransportError, httpx.TimeoutException) as e:
                kind = "timeout" if isinstance(e, httpx.TimeoutException) else "network"
                if attempt >= max_attempts:
                    raise ProviderError(self.info.id, kind, f"{type(e).__name__}: {e}") from e
                if emit:
                    emit(StreamEvent(type="retry", message=f"Connection issue ({type(e).__name__}) — retrying ({attempt}/{max_attempts - 1})…"))
                await asyncio.sleep(min(8.0, 0.8 * 2 ** attempt) + random.random() * 0.5)

    @staticmethod
    async def iter_sse_json(resp: httpx.Response) -> AsyncIterator[dict]:
        """Yield parsed JSON objects from an SSE stream, ignoring comments/keep-alives."""
        buf = ""
        async for raw in resp.aiter_lines():
            line = raw.rstrip("\r")
            if line.startswith(":"):        # provider keep-alive comments
                continue
            if line.startswith("data:"):
                buf = line[5:].strip()
                if buf == "[DONE]":
                    return
                if buf:
                    import json as _json
                    try:
                        yield _json.loads(buf)
                    except _json.JSONDecodeError:
                        pass
                buf = ""
