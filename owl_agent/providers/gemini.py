"""Google Gemini (Generative Language API) provider — streaming, tools, images."""
from __future__ import annotations

import json
from typing import AsyncIterator

import httpx

from .base import Msg, Provider, ProviderError, StreamEvent, Usage


class GeminiProvider(Provider):
    def default_base_url(self) -> str:
        return "https://generativelanguage.googleapis.com/v1beta"

    def auth_headers(self) -> dict:
        return {"Content-Type": "application/json", "x-goog-api-key": self.api_key}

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
    def build_contents(messages: list[Msg]) -> tuple[Optional[dict], list[dict]]:
        system: list[str] = []
        contents: list[dict] = []

        for m in messages:
            if m.role == "system":
                if m.content:
                    system.append(m.content)
            elif m.role == "user":
                parts: list[dict] = []
                for img in m.images or []:
                    parts.append({"inlineData": {"mimeType": img.media_type, "data": img.data}})
                if m.content:
                    parts.append({"text": m.content})
                if parts:
                    contents.append({"role": "user", "parts": parts})
            elif m.role == "assistant":
                parts = []
                if m.content:
                    parts.append({"text": m.content})
                for tc in m.tool_calls or []:
                    try:
                        args = json.loads(tc.arguments or "{}")
                    except json.JSONDecodeError:
                        args = {}
                    if not isinstance(args, dict):
                        args = {}
                    parts.append({"functionCall": {"name": tc.name, "args": args}})
                if parts:
                    contents.append({"role": "model", "parts": parts})
            elif m.role == "tool":
                try:
                    resp_obj = json.loads(m.content)
                except json.JSONDecodeError:
                    resp_obj = {"output": m.content}
                if not isinstance(resp_obj, dict):
                    resp_obj = {"output": str(resp_obj)}
                part = {"functionResponse": {"name": m.name or "tool",
                                             "response": resp_obj}}
                if contents and contents[-1]["role"] == "user" and any(
                        "functionResponse" in p for p in contents[-1]["parts"]):
                    contents[-1]["parts"].append(part)
                else:
                    contents.append({"role": "user", "parts": [part]})
        sys_inst = {"parts": [{"text": "\n\n".join(system)}]} if system else None
        return sys_inst, contents

    @staticmethod
    def build_payload(messages: list[Msg], tools: list[dict], model: str, params: dict) -> dict:
        sys_inst, contents = GeminiProvider.build_contents(messages)
        payload: dict = {"contents": contents}
        if sys_inst:
            payload["systemInstruction"] = sys_inst
        if tools:
            payload["tools"] = [{"functionDeclarations": [
                {"name": t["name"], "description": t["description"],
                 "parameters": t["parameters"]} for t in tools]}]
        gen: dict = {}
        if params.get("temperature") is not None:
            gen["temperature"] = max(0.0, min(2.0, float(params["temperature"])))
        if params.get("max_tokens"):
            gen["maxOutputTokens"] = int(params["max_tokens"])
        if gen:
            payload["generationConfig"] = gen
        return payload

    # -------------------------------------------------------------- stream
    async def stream_chat(self, messages: list[Msg], tools: list[dict], model: str,
                          params: dict) -> AsyncIterator[StreamEvent]:
        url = f"{self.base_url}/models/{model}:streamGenerateContent?alt=sse"
        payload = self.build_payload(messages, tools, model, params)
        retry_events: list[StreamEvent] = []
        resp = await self.open_stream(url, self.auth_headers(), payload,
                                      emit=retry_events.append)
        for ev in retry_events:
            yield ev

        try:
            finish: str | None = None
            usage = Usage()
            call_n = 0

            async for data in self.iter_sse_json(resp):
                if not isinstance(data, dict):
                    continue
                if data.get("error"):
                    err = data["error"]
                    raise ProviderError(self.info.id, "other", str(err.get("message"))[:400])
                u = data.get("usageMetadata") or {}
                if u:
                    usage.prompt_tokens = int(u.get("promptTokenCount") or 0)
                    usage.completion_tokens = int(u.get("candidatesTokenCount") or 0)
                for cand in data.get("candidates") or []:
                    content = cand.get("content") or {}
                    for part in content.get("parts") or []:
                        if "text" in part and part["text"]:
                            yield StreamEvent(type="text", text=part["text"])
                        fc = part.get("functionCall")
                        if fc and fc.get("name"):
                            call_n += 1
                            cid = f"call_{call_n}"
                            args = json.dumps(fc.get("args") or {})
                            yield StreamEvent(type="tool_start", id=cid, name=fc["name"])
                            yield StreamEvent(type="tool_args", id=cid, args=args)
                            yield StreamEvent(type="tool_end", id=cid, args=args)
                    fr = cand.get("finishReason")
                    if fr:
                        finish = fr

            reason = {"MAX_TOKENS": "length"}.get(finish or "", "stop")
            yield StreamEvent(type="finish", reason=reason)
            yield StreamEvent(type="usage", usage=usage)
        except httpx.HTTPError as e:
            raise ProviderError(self.info.id, "network", f"Stream interrupted: {e}") from e
        finally:
            await resp.aclose()

    # -------------------------------------------------------------- models
    async def list_models(self) -> list[str]:
        try:
            r = await self.client.get(f"{self.base_url}/models?pageSize=200",
                                      headers=self.auth_headers())
        except (httpx.TransportError, httpx.TimeoutException) as e:
            kind = "timeout" if isinstance(e, httpx.TimeoutException) else "network"
            raise ProviderError(self.info.id, kind, f"{type(e).__name__}: {e}") from e
        if r.status_code >= 400:
            raise self._error_from_body(r.status_code, r.text[:2000])
        try:
            data = r.json()
            out = []
            for m in data.get("models", []):
                name = (m.get("name") or "").removeprefix("models/")
                if name and "generateContent" in (m.get("supportedGenerationMethods") or []):
                    out.append(name)
            return sorted(out)
        except Exception:
            raise ProviderError(self.info.id, "other", "Unexpected /models response.")
