"""Anthropic Messages API provider (streaming, tool use, images)."""
from __future__ import annotations

import json
from typing import AsyncIterator, Optional

import httpx

from .base import Msg, Provider, ProviderError, StreamEvent, Usage


class AnthropicProvider(Provider):
    def default_base_url(self) -> str:
        return "https://api.anthropic.com/v1"

    def auth_headers(self) -> dict:
        return {
            "Content-Type": "application/json",
            "x-api-key": self.api_key,
            "anthropic-version": "2023-06-01",
        }

    def _error_from_body(self, status: int, body: str) -> ProviderError:
        message = body
        try:
            data = json.loads(body)
            message = str(data.get("error", {}).get("message") or body)
        except Exception:
            pass
        return ProviderError.from_status(self.info.id, status, message[:500])

    # ------------------------------------------------------- request build
    @staticmethod
    def build_messages(messages: list[Msg]) -> tuple[str, list[dict]]:
        """Returns (system, messages) in Anthropic block format."""
        system_parts: list[str] = []
        out: list[dict] = []

        def last() -> Optional[dict]:
            return out[-1] if out else None

        for m in messages:
            if m.role == "system":
                if m.content:
                    system_parts.append(m.content)
            elif m.role == "user":
                blocks: list[dict] = []
                for img in m.images or []:
                    blocks.append({"type": "image",
                                   "source": {"type": "base64", "media_type": img.media_type,
                                              "data": img.data}})
                if m.content:
                    blocks.append({"type": "text", "text": m.content})
                if not blocks:
                    continue
                prev = last()
                if prev and prev.get("role") == "user":
                    prev["content"].extend(blocks)
                else:
                    out.append({"role": "user", "content": blocks})
            elif m.role == "assistant":
                blocks = []
                if m.content:
                    blocks.append({"type": "text", "text": m.content})
                for tc in m.tool_calls or []:
                    try:
                        input_obj = json.loads(tc.arguments or "{}")
                    except json.JSONDecodeError:
                        input_obj = {}
                    blocks.append({"type": "tool_use", "id": tc.id, "name": tc.name,
                                   "input": input_obj})
                if not blocks:
                    continue
                prev = last()
                if prev and prev.get("role") == "assistant":
                    prev["content"].extend(blocks)
                else:
                    out.append({"role": "assistant", "content": blocks})
            elif m.role == "tool":
                block = {"type": "tool_result", "tool_use_id": m.tool_call_id or "",
                         "content": m.content[:60_000],
                         "is_error": m.content.startswith('{"ok": false')}
                prev = last()
                if prev and prev.get("role") == "user" and any(
                        b.get("type") == "tool_result" for b in prev["content"]):
                    prev["content"].append(block)
                else:
                    out.append({"role": "user", "content": [block]})
        return "\n\n".join(system_parts), out

    @staticmethod
    def build_payload(messages: list[Msg], tools: list[dict], model: str, params: dict) -> dict:
        system, msgs = AnthropicProvider.build_messages(messages)
        payload: dict = {
            "model": model,
            "max_tokens": int(params.get("max_tokens") or 4096),
            "messages": msgs,
            "stream": True,
        }
        if system:
            payload["system"] = system
        if tools:
            payload["tools"] = [{"name": t["name"], "description": t["description"],
                                 "input_schema": t["parameters"]} for t in tools]
        temp = params.get("temperature")
        if temp is not None:
            payload["temperature"] = max(0.0, min(1.0, float(temp)))
        return payload

    # -------------------------------------------------------------- stream
    async def stream_chat(self, messages: list[Msg], tools: list[dict], model: str,
                          params: dict) -> AsyncIterator[StreamEvent]:
        url = f"{self.base_url}/messages"
        payload = self.build_payload(messages, tools, model, params)
        retry_events: list[StreamEvent] = []
        resp = await self.open_stream(url, self.auth_headers(), payload,
                                      emit=retry_events.append)
        for ev in retry_events:
            yield ev

        try:
            block_types: dict[int, str] = {}          # block index -> "text"|"tool_use"
            block_ids: dict[int, str] = {}            # tool block index -> tool_use id
            finish: Optional[str] = None
            usage = Usage()

            async for data in self.iter_sse_json(resp):
                etype = data.get("type")
                if etype == "error":
                    err = data.get("error") or {}
                    raise ProviderError(self.info.id, "other", str(err.get("message"))[:400])
                elif etype == "message_start":
                    u = (data.get("message") or {}).get("usage") or {}
                    usage.prompt_tokens = int(u.get("input_tokens") or 0)
                elif etype == "content_block_start":
                    idx = int(data.get("index", 0))
                    block = data.get("content_block") or {}
                    block_types[idx] = block.get("type")
                    if block.get("type") == "tool_use":
                        block_ids[idx] = block.get("id", "")
                        yield StreamEvent(type="tool_start", id=block.get("id", ""),
                                          name=block.get("name", ""))
                elif etype == "content_block_delta":
                    idx = int(data.get("index", 0))
                    d = data.get("delta") or {}
                    if d.get("type") == "text_delta" and d.get("text"):
                        yield StreamEvent(type="text", text=d["text"])
                    elif d.get("type") == "input_json_delta" and d.get("partial_json"):
                        yield StreamEvent(type="tool_args", id=block_ids.get(idx, ""),
                                          args=d["partial_json"])
                elif etype == "content_block_stop":
                    idx = int(data.get("index", 0))
                    if block_types.get(idx) == "tool_use":
                        yield StreamEvent(type="tool_end", id=block_ids.get(idx, ""))
                elif etype == "message_delta":
                    d = data.get("delta") or {}
                    sr = d.get("stop_reason")
                    if sr:
                        finish = sr
                    u = d.get("usage") or {}
                    usage.completion_tokens += int(u.get("output_tokens") or 0)

            reason = {"tool_use": "tool_calls", "max_tokens": "length"}.get(finish or "", "stop")
            yield StreamEvent(type="finish", reason=reason)
            yield StreamEvent(type="usage", usage=usage)
        except httpx.HTTPError as e:
            raise ProviderError(self.info.id, "network", f"Stream interrupted: {e}") from e
        finally:
            await resp.aclose()

    # -------------------------------------------------------------- models
    async def list_models(self) -> list[str]:
        try:
            r = await self.client.get(f"{self.base_url}/models?limit=100",
                                      headers=self.auth_headers())
        except (httpx.TransportError, httpx.TimeoutException) as e:
            kind = "timeout" if isinstance(e, httpx.TimeoutException) else "network"
            raise ProviderError(self.info.id, kind, f"{type(e).__name__}: {e}") from e
        if r.status_code >= 400:
            raise self._error_from_body(r.status_code, r.text[:2000])
        try:
            data = r.json()
            return sorted(m.get("id") for m in data.get("data", []) if m.get("id"))
        except Exception:
            raise ProviderError(self.info.id, "other", "Unexpected /models response.")
