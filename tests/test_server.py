"""API server tests via TestClient (SSE chat included, mock provider only)."""
import json

import pytest
from fastapi.testclient import TestClient

from owl_agent.server import create_app


@pytest.fixture()
def client():
    import os
    os.makedirs("/tmp/owl-test-ws", exist_ok=True)
    app = create_app(workspace="/tmp/owl-test-ws")
    with TestClient(app) as c:
        yield c


def sse_events(resp):
    out = []
    for line in resp.text.split("\n\n"):
        line = line.strip()
        if line.startswith("data:"):
            out.append(json.loads(line[5:]))
    return out


def test_health(client):
    r = client.get("/api/health")
    assert r.status_code == 200
    assert r.json()["ok"] and r.json()["workspace"].endswith("owl-test-ws")


def test_providers_listing(client):
    r = client.get("/api/providers").json()
    ids = [p["id"] for p in r["providers"]]
    for pid in ("openai", "anthropic", "gemini", "openrouter", "groq", "ollama", "mock"):
        assert pid in ids
    mock = next(p for p in r["providers"] if p["id"] == "mock")
    assert mock["requires_key"] is False and mock["local"] is True


def test_key_save_and_mask(client):
    r = client.post("/api/keys/openai", json={"key": "sk-live-abcdef123456"})
    assert r.json()["ok"]
    masked = r.json()["masked"]
    assert "abcdef" not in masked and "…" in masked
    cfg = client.get("/api/config").json()
    assert cfg["keys"]["openai"]["set"] is True
    raw = json.dumps(cfg)
    assert "sk-live-abcdef123456" not in raw          # never leaks the key


def test_key_remove(client):
    client.post("/api/keys/openai", json={"key": "sk-x"})
    assert client.delete("/api/keys/openai").json()["ok"]
    assert client.get("/api/config").json()["keys"]["openai"]["set"] is False


def test_config_update(client):
    r = client.post("/api/config", json={"provider": "mock", "model": "owl-mock-1",
                                         "params": {"temperature": 0.2, "max_steps": 7}})
    assert r.json()["ok"]
    cfg = client.get("/api/config").json()
    assert cfg["provider"] == "mock" and cfg["model"] == "owl-mock-1"
    assert cfg["params"]["temperature"] == 0.2 and cfg["params"]["max_steps"] == 7


def test_chat_requires_message(client):
    assert client.post("/api/chat", json={"message": "  "}).status_code == 400


def test_chat_auth_error_event(client):
    client.post("/api/config", json={"provider": "openai"})
    resp = client.post("/api/chat", json={"message": "hi"})
    evs = sse_events(resp)
    assert evs[0]["type"] == "meta"
    err = evs[-1]
    assert err["type"] == "error" and err["kind"] == "auth"
    assert "hint" in err


def test_chat_stream_with_mock(client):
    client.post("/api/config", json={"provider": "mock", "model": "owl-mock-1"})
    resp = client.post("/api/chat", json={"message": "Hello owl!"})
    evs = sse_events(resp)
    types = [e["type"] for e in evs]
    assert types[0] == "meta" and types[-1] == "done"
    text = "".join(e["text"] for e in evs if e["type"] == "delta")
    assert "Owl Agent" in text
    sid = evs[0]["session"]["id"]
    assert evs[-1]["steps"] == 1

    # session persisted with both messages
    sess = client.get(f"/api/sessions/{sid}").json()
    assert [m["role"] for m in sess["messages"]] == ["user", "assistant"]
    assert "Hello owl!" in sess["messages"][0]["content"]

    # multi-turn continues in the same session
    resp2 = client.post("/api/chat", json={"message": "again", "session_id": sid})
    evs2 = sse_events(resp2)
    assert evs2[-1]["type"] == "done"
    sess2 = client.get(f"/api/sessions/{sid}").json()
    assert len(sess2["messages"]) == 4


def test_session_list_patch_delete(client):
    client.post("/api/config", json={"provider": "mock"})
    resp = client.post("/api/chat", json={"message": "session lifecycle test"})
    sid = sse_events(resp)[0]["session"]["id"]

    listed = client.get("/api/sessions").json()["sessions"]
    assert any(s["id"] == sid for s in listed)

    client.patch(f"/api/sessions/{sid}", json={"title": "renamed"})
    assert client.get(f"/api/sessions/{sid}").json()["title"] == "renamed"

    assert client.delete(f"/api/sessions/{sid}").json()["ok"]
    assert client.get(f"/api/sessions/{sid}").status_code == 404


def test_models_endpoint_mock(client):
    r = client.get("/api/models/mock").json()
    assert r["ok"] and "owl-mock-1" in r["models"]


def test_models_endpoint_no_key(client):
    r = client.get("/api/models/anthropic").json()
    assert r["ok"] is False and r["models"] == []


def test_direct_exec(client):
    r = client.post("/api/exec", json={"name": "list_dir", "args": {"path": "."}}).json()
    assert r["ok"] is True
