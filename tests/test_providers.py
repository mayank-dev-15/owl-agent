"""Wire-format tests: each provider's SSE parser against recorded-style chunks
served by httpx.MockTransport — no network involved."""
import json

import httpx
import pytest

from owl_agent.providers import Msg
from owl_agent.providers.anthropic import AnthropicProvider
from owl_agent.providers.gemini import GeminiProvider
from owl_agent.providers.openai_compat import OpenAICompatProvider


async def collect(provider, messages=None, tools=None):
    events = []
    msgs = messages if messages is not None else [Msg(role="user", content="hi")]
    async for ev in provider.stream_chat(msgs, tools or [], "test-model",
                                         {"temperature": 0.5, "max_tokens": 1024}):
        events.append(ev)
    await provider.close()
    return events


def sse_response(chunks: list[dict | str]) -> httpx.Response:
    body = "".join(
        f"data: {c if isinstance(c, str) else json.dumps(c)}\n\n" for c in chunks)
    return httpx.Response(200, content=body.encode(),
                          headers={"content-type": "text/event-stream"})


def mock_client(handler):
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


# ------------------------------------------------------------------- openai
@pytest.mark.asyncio
async def test_openai_text_stream():
    async def handler(request):
        return sse_response([
            {"choices": [{"delta": {"role": "assistant", "content": "Hello "}}]},
            {"choices": [{"delta": {"content": "owl!"}}]},
            {"choices": [{"delta": {}, "finish_reason": "stop"}]},
            {"choices": [], "usage": {"prompt_tokens": 9, "completion_tokens": 4}},
            "[DONE]",
        ])

    p = OpenAICompatProvider(api_key="sk-test", client=mock_client(handler))
    events = await collect(p)
    text = "".join(e.text for e in events if e.type == "text")
    assert text == "Hello owl!"
    assert any(e.type == "finish" and e.reason == "stop" for e in events)
    usage = [e for e in events if e.type == "usage"][0].usage
    assert usage.prompt_tokens == 9 and usage.completion_tokens == 4


@pytest.mark.asyncio
async def test_openai_tool_stream_and_payload():
    seen = {}

    async def handler(request: httpx.Request):
        seen["payload"] = json.loads(request.content)
        seen["auth"] = request.headers.get("authorization")
        return sse_response([
            {"choices": [{"delta": {"content": "checking"}}]},
            {"choices": [{"delta": {"tool_calls": [
                {"index": 0, "id": "c1", "function": {"name": "read_file",
                                                      "arguments": "{\"path\":"}}]}}]},
            {"choices": [{"delta": {"tool_calls": [
                {"index": 0, "function": {"arguments": " \"a.txt\"}"}}]}}]},
            {"choices": [{"delta": {}, "finish_reason": "tool_calls"}]},
            "[DONE]",
        ])

    p = OpenAICompatProvider(api_key="sk-test", client=mock_client(handler))
    tools = [{"name": "read_file", "description": "d", "parameters": {"type": "object"}}]
    msgs = [Msg(role="system", content="sys"),
            Msg(role="user", content="read a.txt"),
            Msg(role="assistant", content="", tool_calls=[]),
            Msg(role="tool", tool_call_id="c9", name="read_file", content='{"ok":true}')]
    events = await collect(p, msgs, tools)

    payload = seen["payload"]
    assert seen["auth"] == "Bearer sk-test"
    assert payload["stream"] is True
    assert payload["tools"][0]["function"]["name"] == "read_file"
    assert payload["messages"][0] == {"role": "system", "content": "sys"}
    assert payload["messages"][-1]["role"] == "tool"
    assert payload["messages"][2]["role"] == "assistant"

    assert "".join(e.text for e in events if e.type == "text") == "checking"
    starts = [e for e in events if e.type == "tool_start"]
    assert starts and starts[0].id == "c1" and starts[0].name == "read_file"
    args = "".join(e.args for e in events if e.type == "tool_args")
    assert json.loads(args) == {"path": "a.txt"}
    assert any(e.type == "finish" and e.reason == "tool_calls" for e in events)


@pytest.mark.asyncio
async def test_openai_auth_error_mapping():
    async def handler(request):
        return httpx.Response(401, json={"error": {"message": "Incorrect API key"}})

    p = OpenAICompatProvider(api_key="bad", client=mock_client(handler))
    with pytest.raises(Exception) as ei:
        await collect(p)
    assert getattr(ei.value, "kind", "") == "auth"
    assert "Incorrect API key" in str(ei.value)


# ---------------------------------------------------------------- anthropic
@pytest.mark.asyncio
async def test_anthropic_tool_stream():
    async def handler(request):
        return sse_response([
            {"type": "message_start", "message": {"usage": {"input_tokens": 11}}},
            {"type": "content_block_start", "index": 0,
             "content_block": {"type": "text", "text": ""}},
            {"type": "content_block_delta", "index": 0,
             "delta": {"type": "text_delta", "text": "Let me look"}},
            {"type": "content_block_stop", "index": 0},
            {"type": "content_block_start", "index": 1,
             "content_block": {"type": "tool_use", "id": "toolu_1", "name": "list_dir"}},
            {"type": "content_block_delta", "index": 1,
             "delta": {"type": "input_json_delta", "partial_json": "{\"path\": \".\"}"}},
            {"type": "content_block_stop", "index": 1},
            {"type": "message_delta", "delta": {"stop_reason": "tool_use"},
             "usage": {"output_tokens": 7}},
            {"type": "message_stop"},
        ])

    p = AnthropicProvider(api_key="k", client=mock_client(handler))
    events = await collect(p)

    assert "".join(e.text for e in events if e.type == "text") == "Let me look"
    starts = [e for e in events if e.type == "tool_start"]
    assert starts[0].id == "toolu_1" and starts[0].name == "list_dir"
    assert any(e.type == "tool_args" and e.id == "toolu_1" and
               json.loads(e.args) == {"path": "."} for e in events)
    assert any(e.type == "finish" and e.reason == "tool_calls" for e in events)


@pytest.mark.asyncio
async def test_anthropic_payload_conversion():
    seen = {}

    async def handler(request):
        seen["payload"] = json.loads(request.content)
        seen["headers"] = dict(request.headers)
        return sse_response([
            {"type": "message_start", "message": {"usage": {"input_tokens": 1}}},
            {"type": "message_delta", "delta": {"stop_reason": "end_turn"},
             "usage": {"output_tokens": 2}},
            {"type": "message_stop"},
        ])

    p = AnthropicProvider(api_key="k", client=mock_client(handler))
    msgs = [
        Msg(role="system", content="be brief"),
        Msg(role="user", content="hi"),
        Msg(role="assistant", content="running",
            tool_calls=[{"id": "t1", "name": "read_file", "arguments": "{\"path\":\"x\"}"}]),
        Msg(role="tool", tool_call_id="t1", name="read_file", content='{"ok": false, "error": "boom"}'),
    ]
    tools = [{"name": "read_file", "description": "d", "parameters": {"type": "object"}}]
    await collect(p, msgs, tools)

    payload = seen["payload"]
    assert seen["headers"].get("x-api-key") == "k"
    assert payload["system"] == "be brief"
    assert payload["max_tokens"] == 1024
    assert payload["tools"][0]["input_schema"]["type"] == "object"
    roles = [m["role"] for m in payload["messages"]]
    assert roles == ["user", "assistant", "user"]
    tool_result = payload["messages"][-1]["content"][0]
    assert tool_result["type"] == "tool_result" and tool_result["is_error"] is True


# ------------------------------------------------------------------- gemini
@pytest.mark.asyncio
async def test_gemini_function_call_stream():
    async def handler(request):
        assert "streamGenerateContent" in str(request.url)
        return sse_response([
            {"candidates": [{"content": {"parts": [{"text": "peek"}], "role": "model"}}],
             "usageMetadata": {"promptTokenCount": 8, "candidatesTokenCount": 2}},
            {"candidates": [{"content": {"parts": [
                {"functionCall": {"name": "list_dir", "args": {"path": "."}}}]},
                "finishReason": "STOP"}]},
        ])

    p = GeminiProvider(api_key="g", client=mock_client(handler))
    events = await collect(p)

    assert "peek" in "".join(e.text for e in events if e.type == "text")
    starts = [e for e in events if e.type == "tool_start"]
    assert starts[0].name == "list_dir"
    args = [e for e in events if e.type == "tool_args"][0]
    assert json.loads(args.args) == {"path": "."}
    assert any(e.type == "finish" and e.reason == "stop" for e in events)


@pytest.mark.asyncio
async def test_gemini_payload_conversion():
    seen = {}

    async def handler(request):
        seen["payload"] = json.loads(request.content)
        return sse_response([
            {"candidates": [{"content": {"parts": [{"text": "ok"}], "role": "model"},
                             "finishReason": "STOP"}]},
        ])

    p = GeminiProvider(api_key="g", client=mock_client(handler))
    msgs = [
        Msg(role="system", content="sys prompt"),
        Msg(role="user", content="hello"),
        Msg(role="assistant", content="",
            tool_calls=[{"id": "c1", "name": "read_file", "arguments": "{\"path\":\"a\"}"}]),
        Msg(role="tool", tool_call_id="c1", name="read_file", content='{"ok": true}'),
    ]
    await collect(p, msgs, [])

    payload = seen["payload"]
    assert payload["systemInstruction"]["parts"][0]["text"] == "sys prompt"
    roles = [c["role"] for c in payload["contents"]]
    assert roles == ["user", "model", "user"]
    fc = payload["contents"][1]["parts"][0]["functionCall"]
    assert fc == {"name": "read_file", "args": {"path": "a"}}
    fr = payload["contents"][2]["parts"][0]["functionResponse"]
    assert fr["name"] == "read_file" and fr["response"]["ok"] is True


# ------------------------------------------------------------------- retry
@pytest.mark.asyncio
async def test_openai_retries_on_500_then_succeeds():
    calls = {"n": 0}

    async def handler(request):
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(500, json={"error": {"message": "server hiccup"}})
        return sse_response([
            {"choices": [{"delta": {"content": "recovered"}}]},
            {"choices": [{"delta": {}, "finish_reason": "stop"}]},
            "[DONE]",
        ])

    p = OpenAICompatProvider(api_key="k", client=mock_client(handler))
    events = await collect(p)
    assert calls["n"] == 2
    assert "recovered" in "".join(e.text for e in events if e.type == "text")
    assert any(e.type == "retry" for e in events)
