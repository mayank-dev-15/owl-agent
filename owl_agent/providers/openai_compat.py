"""OpenAI-compatible chat-completions provider (streaming, tools, images).

Used for: openai, openrouter, groq, deepseek, together, ollama, lmstudio —
anything speaking ``POST {base}/chat/completions``.
"""
from __future__ import annotations

import json
from typing import AsyncIterator, Optional

import httpx

from .base import Msg, Provider, ProviderError, StreamEvent, Usage


class OpenAICompatProvider(Provider):
    def default_base_url(self) -> str:
        return "https://api.openai.com/v1"

    def auth_headers(self) -> dict:
        h = {"Content-Type": "application/json"}
        if self.api_key:
            h["Authorization"] = f"Bearer {self.api_key}"
        return h

    # ------------------------------------------------------- request build
    @staticmethod
    def build_messages(messages: list[Msg]) -> list[dict]:
        out: list[dict] = []
        for m in messages:
            if m.role == "system":
                out.append({"role": "system", "content": m.content})
            elif m.role == "user":
                if m.images:
                    parts: list[dict] = []
                    if m.content:
                        parts.append({"type": "text", "text": m.content})
                    for img in m.images:
                        parts.append({"type": "image_url",
                                      "image_url": {"url": f"data:{img.media_type};base64,{img.data}"}})
                    out.append({"role": "user", "content": parts})
                else:
                    out.append({"role": "user", "content": m.content})
            elif m.role == "assistant":
                entry: dict = {"role": "assistant", "content": m.content or None}
                if m.tool_calls:
                    entry["tool_calls"] = [
                        {"id": tc.id, "type": "function",
                         "function": {"name": tc.name, "arguments": tc.arguments or "{}"}}
                        for tc in m.tool_calls
                    ]
                out.append(entry)
            elif m.role == "tool":
                out.append({"role": "tool", "tool_call_id": m.tool_call_id or "",
                            "content": m.content})
        return out

    @staticmethod
    def build_payload(messages: list[Msg], tools: list[dict], model: str, params: dict) -> dict:
        payload: dict = {
            "model": model,
            "messages": OpenAICompatProvider.build_messages(messages),
            "stream": True,
            "stream_options": {"include_usage": True},
        }
        if tools:
            payload["tools"] = [{"type": "function", "function": {
                "name": t["name"], "description": t["description"],
                "parameters": t["parameters"]}} for t in tools]
        temp = params.get("temperature")
        if temp is not None:
            payload["temperature"] = max(0.0, min(2.0, float(temp)))
        mt = params.get("max_tokens")
        if mt:
            payload["max_tokens"] = int(mt)
        return payload

    # -------------------------------------------------------------- stream
    async def stream_chat(self, messages: list[Msg], tools: list[dict], model: str,
                          params: dict) -> AsyncIterator[StreamEvent]:
        url = f"{self.base_url}/chat/completions"
        payload = self.build_payload(messages, tools, model, params)
        emit_retry = None  # retries are emitted through the queue below
        retry_events: list[StreamEvent] = []

        def emit(ev: StreamEvent) -> None:
            retry_events.append(ev)

        resp = await self.open_stream(url, self.auth_headers(), payload, emit=emit)
        for ev in retry_events:
            yield ev

        try:
            # pending tool calls indexed by the provider's `index` field
            pending: dict[int, dict] = {}
            finish: Optional[str] = None
            usage: Optional[Usage] = None

            async for data in self.iter_sse_json(resp):
                if not isinstance(data, dict):
                    continue
                if isinstance(data.get("error"), (dict, str)):
                    err = data["error"]
                    msg = err.get("message") if isinstance(err, dict) else str(err)
                    raise ProviderError(self.info.id, "other", str(msg)[:400])
                if data.get("usage"):
                    u = data["usage"]
                    usage = Usage(int(u.get("prompt_tokens") or 0),
                                  int(u.get("completion_tokens") or 0))
                choices = data.get("choices") or []
                if not choices:
                    continue
                ch = choices[0]
                delta = ch.get("delta") or {}
                text = delta.get("content")
                if text:
                    yield StreamEvent(type="text", text=text)
                if delta.get("reasoning_content"):     # deepseek-r1 style — shown as text
                    pass  # ignored: keep the transcript clean
                for tc in delta.get("tool_calls") or []:
                    idx = int(tc.get("index", 0))
                    slot = pending.setdefault(idx, {"id": "", "name": "", "args": "", "started": False})
                    if tc.get("id"):
                        slot["id"] = tc["id"]
                    fn = tc.get("function") or {}
                    if fn.get("name"):
                        slot["name"] = fn["name"]
                    if slot["name"] and not slot["started"]:
                        slot["started"] = True
                        yield StreamEvent(type="tool_start", id=slot["id"] or f"call_{idx}",
                                          name=slot["name"])
                    if fn.get("arguments"):
                        slot["args"] += fn["arguments"]
                        yield StreamEvent(type="tool_args", id=slot["id"] or f"call_{idx}",
                                          args=fn["arguments"])
                if ch.get("finish_reason"):
                    finish = ch["finish_reason"]

            for idx in sorted(pending):
                slot = pending[idx]
                yield StreamEvent(type="tool_end", id=slot["id"] or f"call_{idx}",
                                  name=slot["name"], args=slot["args"] or "{}")
            reason = {"tool_calls": "tool_calls", "length": "length"}.get(finish or "", "stop")
            yield StreamEvent(type="finish", reason=reason)
            if usage:
                yield StreamEvent(type="usage", usage=usage)
        except ProviderError:
            raise
        except httpx.HTTPError as e:
            raise ProviderError(self.info.id, "network", f"Stream interrupted: {e}") from e
        finally:
            await resp.aclose()

    # -------------------------------------------------------------- models
    async def list_models(self) -> list[str]:
        try:
            r = await self.client.get(f"{self.base_url}/models", headers=self.auth_headers())
        except (httpx.TransportError, httpx.TimeoutException) as e:
            kind = "timeout" if isinstance(e, httpx.TimeoutException) else "network"
            raise ProviderError(self.info.id, kind, f"{type(e).__name__}: {e}") from e
        if r.status_code >= 400:
            raise self._error_from_body(r.status_code, r.text[:2000])
        try:
            data = r.json()
            ids = [m.get("id") for m in (data.get("data") or data.get("models") or []) if m.get("id")]
            return sorted(str(i) for i in ids)
        except Exception:
            raise ProviderError(self.info.id, "other", "Unexpected /models response.")
