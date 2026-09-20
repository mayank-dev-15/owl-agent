"""Mock provider — no key, no network. Lets you try the agent offline
and keeps the test-suite hermetic.

Accepts an optional script: a list of steps consumed one per model turn.
A step is ``{"text": "..."}`` (streamed as the reply) or
``{"tool": name, "args": {...}}`` (emitted as a tool call). When the
conversation ends with a tool result, the next *text* step is used.
"""
from __future__ import annotations

import json
from typing import AsyncIterator

from .base import Msg, ProviderInfo, StreamEvent, Usage


class MockProvider:
    """Duck-types the Provider interface (no HTTP involved)."""

    def __init__(self, api_key: str = "", base_url: str = "", script: list[dict] | None = None):
        self.info = ProviderInfo(
            id="mock", name="Mock (offline demo)", default_model="owl-mock-1",
            models_hint=["owl-mock-1", "owl-mock-mini"], requires_key=False, local=True,
            docs_url="https://github.com/", key_url="")
        self.api_key = ""
        self.script: list[dict] = list(script or [])

    @staticmethod
    def _default_script(messages: list[Msg]) -> list[dict]:
        last_user = next((m for m in reversed(messages) if m.role == "user"), None)
        if last_user and last_user.content.strip().lower().startswith("/demo"):
            return [
                {"tool": "list_dir", "args": {"path": "."}},
                {"text": "That was a **live tool call** 🔧 — I invoked `list_dir` on the "
                         "workspace and got the real listing back (see the tool card "
                         "above). With a real provider, this same loop reads files, runs "
                         "commands and solves multi-step tasks.\n\n"
                         "Now open **Settings** and add your own API key to chat for real."},
            ]
        if messages and messages[-1].role == "tool":
            return [{"text": "I ran the tool and everything checked out. ✅"}]
        return [{
            "text": "Hi! I'm **Owl Agent** running with the offline *mock* provider — "
                    "I stream tokens, render tool calls and run local tools, but I don't "
                    "call any real model. Open **Settings** and add your own API key "
                    "(OpenAI, Anthropic, Gemini, OpenRouter, Groq, DeepSeek, Together, "
                    "Ollama or LM Studio) to chat for real. "
                    "Try `/demo` to watch me run a tool."},
        ]

    async def close(self) -> None:
        return None

    async def list_models(self) -> list[str]:
        return ["owl-mock-1", "owl-mock-mini"]

    async def check_connection(self) -> dict:
        return {"ok": True, "models": 2}

    async def stream_chat(self, messages: list[Msg], tools: list[dict], model: str,
                          params: dict) -> AsyncIterator[StreamEvent]:
        """One script step per model turn; default behaviour when unscripted."""
        if not self.script:
            self.script = self._default_script(messages)

        step = self.script.pop(0)
        if "tool" in step:
            name, args = step["tool"], json.dumps(step.get("args", {}))
            yield StreamEvent(type="tool_start", id="call_mock_1", name=name)
            yield StreamEvent(type="tool_args", id="call_mock_1", args=args)
            yield StreamEvent(type="tool_end", id="call_mock_1", args=args)
            yield StreamEvent(type="finish", reason="tool_calls")
            yield StreamEvent(type="usage", usage=Usage(12, 8))
            return

        async for ev in _stream_text(step.get("text", "Done.")):
            yield ev


async def _stream_text(text: str, n: int = 24):
    for i in range(0, len(text), n):
        yield StreamEvent(type="text", text=text[i:i + n])
    yield StreamEvent(type="finish", reason="stop")
    yield StreamEvent(type="usage", usage=Usage(24, max(1, len(text) // 4)))
