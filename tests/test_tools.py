import json
from pathlib import Path

from owl_agent.tools import ToolContext, execute_tool, build_toolset


def make_ctx(tmp_path: Path, allow_shell=True, allow_web=True) -> ToolContext:
    return ToolContext(workspace=tmp_path, allow_shell=allow_shell,
                       allow_web=allow_web, shell_timeout=30)


def run(ctx, name, args):
    return json.loads(execute_tool(ctx, name, json.dumps(args)))


def test_write_read_edit(tmp_path):
    ctx = make_ctx(tmp_path)
    r = run(ctx, "write_file", {"path": "a/b.txt", "content": "hello\nworld\n"})
    assert r["ok"]
    r = run(ctx, "read_file", {"path": "a/b.txt"})
    assert r["ok"] and "world" in r["content"]
    r = run(ctx, "edit_file", {"path": "a/b.txt", "old_text": "world", "new_text": "owl"})
    assert r["ok"]
    r = run(ctx, "read_file", {"path": "a/b.txt"})
    assert "owl" in r["content"] and "world" not in r["content"]


def test_sandbox_escape_blocked(tmp_path):
    ctx = make_ctx(tmp_path)
    outside = tmp_path.parent / "outside.txt"
    outside.write_text("secret")
    r = run(ctx, "read_file", {"path": str(outside)})
    assert not r["ok"] and "workspace" in r["error"].lower()
    r = run(ctx, "write_file", {"path": "../escaped.txt", "content": "x"})
    assert not r["ok"]
    r = run(ctx, "edit_file", {"path": "/etc/passwd", "old_text": "root", "new_text": "x"})
    assert not r["ok"]


def test_edit_needs_unique_match(tmp_path):
    ctx = make_ctx(tmp_path)
    run(ctx, "write_file", {"path": "f.txt", "content": "aaa\naaa\n"})
    r = run(ctx, "edit_file", {"path": "f.txt", "old_text": "aaa", "new_text": "b"})
    assert not r["ok"] and "2 times" in r["error"]
    r = run(ctx, "edit_file", {"path": "f.txt", "old_text": "zzz", "new_text": "b"})
    assert not r["ok"]


def test_list_and_search(tmp_path):
    ctx = make_ctx(tmp_path)
    run(ctx, "write_file", {"path": "src/mod.py", "content": "def owl():\n    return 42\n"})
    r = run(ctx, "list_dir", {"path": "."})
    assert r["ok"] and any("src/" in e for e in r["entries"])
    r = run(ctx, "search_files", {"query": "owl"})
    assert r["ok"] and r["matches"] and "mod.py" in r["matches"][0]
    r = run(ctx, "search_files", {"query": "ow.()", "regex": True})
    assert r["ok"] and r["matches"]


def test_run_command(tmp_path):
    ctx = make_ctx(tmp_path)
    r = run(ctx, "run_command", {"command": "echo owl-$OWL_WORKSPACE_NAME; pwd"})
    assert r["ok"] and r["exit_code"] == 0
    assert r["stdout"].strip().endswith(str(tmp_path).split("/")[-1]) or "owl-" in r["stdout"]
    r = run(ctx, "run_command", {"command": "echo oops >&2; exit 3"})
    assert not r["ok"] and r["exit_code"] == 3 and "oops" in r["stderr"]


def test_run_command_blocklist(tmp_path):
    ctx = make_ctx(tmp_path)
    for cmd in ["rm -rf /", "shutdown now", ":(){ :|:& };:"]:
        r = run(ctx, "run_command", {"command": cmd})
        assert not r["ok"] and "blocklist" in r["error"]


def test_shell_disabled(tmp_path):
    ctx = make_ctx(tmp_path, allow_shell=False)
    r = run(ctx, "run_command", {"command": "echo hi"})
    assert not r["ok"] and "disabled" in r["error"]
    schemas = build_toolset(ctx)
    assert "run_command" not in [t["name"] for t in schemas]


def test_fetch_url_rejects_non_http(tmp_path):
    ctx = make_ctx(tmp_path)
    r = run(ctx, "fetch_url", {"url": "ftp://example.com"})
    assert not r["ok"]


def test_bad_json_args(tmp_path):
    ctx = make_ctx(tmp_path)
    res = execute_tool(ctx, "read_file", "{not json")
    assert json.loads(res)["ok"] is False
    res = execute_tool(ctx, "read_file", "{}")
    assert json.loads(res)["ok"] is False  # missing required arg
    res = execute_tool(ctx, "nonexistent_tool", "{}")
    assert json.loads(res)["ok"] is False


def test_binary_file(tmp_path):
    ctx = make_ctx(tmp_path)
    (tmp_path / "bin.dat").write_bytes(b"\x00\x01\x02owl")
    r = run(ctx, "read_file", {"path": "bin.dat"})
    assert not r["ok"] and "binary" in r["error"].lower()
