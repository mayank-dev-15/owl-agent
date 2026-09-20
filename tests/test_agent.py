"""End-to-end agent loop tests with the scripted MockProvider (no network)."""
import json

import pytest

from owl_agent.agent import Agent
from owl_agent.providers import Msg
from owl_agent.providers.mock import MockProvider
from owl_agent.tools import ToolContext


def make_ctx(tmp_path) -> ToolContext:
    return ToolContext(workspace=tmp_path, allow_shell=True, allow_web=False,
                       shell_timeout=30)


async def run_agent(tmp_path, script, history=None, max_steps=25):
    events = []
    provider = MockProvider(script=script)
    agent = Agent(provider, "owl-mock-1", make_ctx(tmp_path),
                  {"temperature": 0.5, "max_tokens": 1024, "max_steps": max_steps},
                  events.append)
    result = await agent.run(history or [])
    await provider.close()
    return result, events


@pytest.mark.asyncio
async def test_plain_text_reply(tmp_path):
    result, events = await run_agent(
        tmp_path, [{"text": "Hello from the mock."}])
    assert not result.stopped and result.error is None
    assert result.reply.content == "Hello from the mock."
    assert result.steps == 1
    types = [e["type"] for e in events]
    assert "delta" in types and types[-1] == "done"


@pytest.mark.asyncio
async def test_tool_roundtrip(tmp_path):
    script = [
        {"tool": "write_file", "args": {"path": "notes.txt", "content": "owls are great"}},
        {"tool": "read_file", "args": {"path": "notes.txt"}},
        {"text": "Wrote and verified notes.txt."},
    ]
    result, events = await run_agent(tmp_path, script)
    assert result.reply.content == "Wrote and verified notes.txt."
    assert result.steps == 3

    roles = [m.role for m in result.new_messages]
    assert roles.count("assistant") == 3 and roles.count("tool") == 2

    # the file actually exists in the workspace
    assert (tmp_path / "notes.txt").read_text() == "owls are great"

    tr_events = [e for e in events if e["type"] == "tool_result"]
    assert len(tr_events) == 2
    assert all(e["ok"] for e in tr_events)


@pytest.mark.asyncio
async def test_tool_failure_is_fed_back(tmp_path):
    script = [
        {"tool": "read_file", "args": {"path": "missing.txt"}},
        {"text": "The file did not exist; I'll report that."},
    ]
    result, events = await run_agent(tmp_path, script)
    assert result.reply and "did not exist" in result.reply.content
    fail = [e for e in events if e["type"] == "tool_result" and not e["ok"]]
    assert fail and "No such file" in fail[0]["result"]


@pytest.mark.asyncio
async def test_max_steps_guard(tmp_path):
    script = [{"tool": "list_dir", "args": {}}] * 5
    result, events = await run_agent(tmp_path, script, max_steps=3)
    assert result.steps == 3
    assert any(e["type"] == "notice" and "step limit" in e["message"] for e in events)
    assert not any(e["type"] == "error" for e in events)


@pytest.mark.asyncio
async def test_history_is_used(tmp_path):
    # scripted: reply after tool — proves the tool result reached the model
    calls = {}

    class Spy(MockProvider):
        async def stream_chat(self, messages, tools, model, params):
            calls["last_role"] = messages[-1].role
            calls["tools"] = [t["name"] for t in tools]
            async for ev in super().stream_chat(messages, tools, model, params):
                yield ev

    provider = Spy(script=[
        {"tool": "run_command", "args": {"command": "echo hi"}},
        {"text": "done"},
    ])
    events = []
    agent = Agent(provider, "m", make_ctx(tmp_path),
                  {"max_steps": 10, "max_tokens": 1024, "temperature": 0.5}, events.append)
    result = await agent.run([Msg(role="user", content="run echo hi")])
    assert result.reply.content == "done"
    assert calls["last_role"] == "tool"
    assert "run_command" in calls["tools"]
    tool_msg = [m for m in result.new_messages if m.role == "tool"][0]
    assert json.loads(tool_msg.content)["stdout"].strip() == "hi"


@pytest.mark.asyncio
async def test_mock_demo_tool(tmp_path):
    """`/demo` through the default mock script performs a real tool roundtrip."""
    provider = MockProvider()
    events = []
    agent = Agent(provider, "owl-mock-1", make_ctx(tmp_path),
                  {"max_steps": 10, "max_tokens": 1024, "temperature": 0.5}, events.append)
    result = await agent.run([Msg(role="user", content="/demo")])
    types = [e["type"] for e in events]
    assert "tool_call" in types and "tool_result" in types
    assert result.reply and "tool call" in result.reply.content
    assert result.steps == 2
