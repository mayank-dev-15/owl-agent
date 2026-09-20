"""Local tools the agent can call — file ops, shell, search, web fetch.

File tools are **confinined to the workspace root** (path traversal is
rejected). Shell commands run with cwd = workspace, a hard timeout, output
caps and a blocklist for catastrophic commands.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import shlex
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path
from typing import Optional

import httpx

MAX_READ_BYTES = 200_000
MAX_WRITE_BYTES = 2_000_000
MAX_LIST_ENTRIES = 500
MAX_SEARCH_RESULTS = 60
MAX_TOOL_RESULT = 16_000            # chars fed back to the model per tool result
SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", ".mypy_cache",
             ".pytest_cache", "dist", "build", ".next", ".tox", ".ruff_cache",
             ".owl-agent"}

TOOL_SCHEMAS: list[dict] = [
    {
        "name": "read_file",
        "description": "Read a text file in the workspace. Returns the file content "
                       "(optionally a line range).",
        "parameters": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Relative or absolute path inside the workspace."},
                "start_line": {"type": "integer", "description": "Optional 1-based first line."},
                "end_line": {"type": "integer", "description": "Optional 1-based last line (inclusive)."},
            },
            "required": ["path"],
        },
    },
    {
        "name": "write_file",
        "description": "Create or overwrite a text file with the given content. "
                       "Parent directories are created automatically.",
        "parameters": {
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "content": {"type": "string"},
            },
            "required": ["path", "content"],
        },
    },
    {
        "name": "edit_file",
        "description": "Replace an exact, unique snippet in a file with new text. "
                       "old_text must match exactly once.",
        "parameters": {
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "old_text": {"type": "string"},
                "new_text": {"type": "string"},
            },
            "required": ["path", "old_text", "new_text"],
        },
    },
    {
        "name": "list_dir",
        "description": "List a directory in the workspace (name, type, size).",
        "parameters": {
            "type": "object",
            "properties": {"path": {"type": "string", "description": "Defaults to '.'"}},
        },
    },
    {
        "name": "search_files",
        "description": "Grep-like text search across workspace files. Returns "
                       "file:line: match snippets.",
        "parameters": {
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "path": {"type": "string", "description": "Subdirectory to search; defaults to '.'"},
                "regex": {"type": "boolean", "description": "Treat query as a regex (default false)."},
            },
            "required": ["query"],
        },
    },
    {
        "name": "run_command",
        "description": "Run a shell command (bash) inside the workspace and return "
                       "stdout/stderr/exit code. Use for builds, tests, git, etc.",
        "parameters": {
            "type": "object",
            "properties": {
                "command": {"type": "string"},
                "timeout": {"type": "integer", "description": "Seconds, default 60, max 600."},
            },
            "required": ["command"],
        },
    },
    {
        "name": "fetch_url",
        "description": "Fetch a web page/API over HTTP(S) and return readable text "
                       "(HTML is stripped) or raw JSON.",
        "parameters": {
            "type": "object",
            "properties": {
                "url": {"type": "string"},
                "max_chars": {"type": "integer", "description": "Default 8000, max 50000."},
            },
            "required": ["url"],
        },
    },
]

TOOL_NAMES = [t["name"] for t in TOOL_SCHEMAS]
TOOL_BY_NAME = {t["name"]: t for t in TOOL_SCHEMAS}

_BLOCKED = [
    r"rm\s+(-[a-z]*[rf][a-z]*\s+)*[/~]\s*$",          # rm -rf /  or  rm -rf ~
    r"(?:sudo\s+)?(?:mkfs|fdisk|parted|dd)\b[^|]*of=/dev/(?:sd|nvme|vd|hd)",
    r":\(\)\s*\{\s*:\s*\|\s*:\s*&\s*\}\s*;\s*:",       # fork bomb
    r"\b(?:shutdown|reboot|halt|poweroff|init\s+0)\b",
    r">\s*/dev/sd[a-z]",
    r"chmod\s+-R\s+777\s+/",
    r"curl\s+[^\|]*\|\s*(?:sudo\s+)?(?:ba)?sh\b",
]


@dataclass
class ToolContext:
    workspace: Path
    allow_shell: bool = True
    allow_web: bool = True
    shell_timeout: int = 60


class ToolRejected(Exception):
    pass


# ------------------------------------------------------------------ helpers
def _safe_path(ctx: ToolContext, raw: str) -> Path:
    root = ctx.workspace.resolve()
    p = Path(str(raw)).expanduser()
    cand = (p if p.is_absolute() else root / p).resolve()
    if cand != root and root not in cand.parents:
        raise ToolRejected(f"Path escapes the workspace (root: {root}). Use relative paths.")
    return cand


def _result(payload: dict) -> str:
    text = json.dumps(payload, ensure_ascii=False)
    if len(text) > MAX_TOOL_RESULT:
        text = text[:MAX_TOOL_RESULT] + f"\n…[truncated, {len(text)} chars total]"
    return text


def _ok(**kw) -> str:
    return _result({"ok": True, **kw})


def _err(msg: str) -> str:
    return _result({"ok": False, "error": msg[:2000]})


def _validate_args(name: str, args: dict) -> str | None:
    schema = TOOL_BY_NAME.get(name)
    if not schema:
        return f"Unknown tool '{name}'."
    for req in schema["parameters"].get("required", []):
        if req not in args or args[req] in (None, ""):
            return f"Missing required argument '{req}'."
    return None


# ------------------------------------------------------------------- tools
def t_read_file(ctx: ToolContext, args: dict) -> str:
    try:
        path = _safe_path(ctx, args["path"])
    except ToolRejected as e:
        return _err(str(e))
    if not path.exists():
        return _err(f"No such file: {args['path']}")
    if path.is_dir():
        return _err(f"'{args['path']}' is a directory — use list_dir.")
    try:
        raw = path.read_bytes()
    except OSError as e:
        return _err(f"Cannot read: {e}")
    if b"\0" in raw[:4096]:
        return _err("Binary file — cannot display as text.")
    text = raw[:MAX_READ_BYTES].decode("utf-8", "replace")
    note = "" if len(raw) <= MAX_READ_BYTES else f"\n…[truncated at {MAX_READ_BYTES} bytes]"
    start = int(args.get("start_line") or 1)
    end = int(args.get("end_line") or 0)
    if start > 1 or end:
        lines = text.splitlines()
        sel = lines[start - 1:end]
        header = f"[lines {start}–{end or len(lines)} of {len(lines)}]"
        return _ok(file=args["path"], content=header + "\n" + "\n".join(sel) + note)
    return _ok(file=args["path"], content=text + note, bytes=len(raw))


def t_write_file(ctx: ToolContext, args: dict) -> str:
    try:
        path = _safe_path(ctx, args["path"])
    except ToolRejected as e:
        return _err(str(e))
    content = str(args.get("content", ""))
    if len(content.encode("utf-8")) > MAX_WRITE_BYTES:
        return _err(f"Content exceeds {MAX_WRITE_BYTES} bytes — split into chunks.")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    except OSError as e:
        return _err(f"Cannot write: {e}")
    return _ok(file=args["path"], bytes_written=len(content.encode("utf-8")))


def t_edit_file(ctx: ToolContext, args: dict) -> str:
    try:
        path = _safe_path(ctx, args["path"])
    except ToolRejected as e:
        return _err(str(e))
    if not path.exists():
        return _err(f"No such file: {args['path']}")
    old, new = str(args["old_text"]), str(args["new_text"])
    text = path.read_text(encoding="utf-8", errors="replace")
    n = text.count(old)
    if n == 0:
        return _err("old_text not found in file — copy it exactly (including whitespace).")
    if n > 1:
        return _err(f"old_text matches {n} times — add surrounding context to make it unique.")
    path.write_text(text.replace(old, new, 1), encoding="utf-8")
    return _ok(file=args["path"], replaced=1)


def t_list_dir(ctx: ToolContext, args: dict) -> str:
    try:
        path = _safe_path(ctx, args.get("path") or ".")
    except ToolRejected as e:
        return _err(str(e))
    if not path.is_dir():
        return _err(f"Not a directory: {args.get('path', '.')}")
    entries = []
    try:
        for child in sorted(path.iterdir(), key=lambda c: (c.is_file(), c.name.lower())):
            if child.name in SKIP_DIRS and child.is_dir():
                continue
            if child.is_dir():
                entries.append(child.name + "/")
            else:
                try:
                    size = child.stat().st_size
                except OSError:
                    size = 0
                entries.append(f"{child.name}  ({size:,} B)")
            if len(entries) >= MAX_LIST_ENTRIES:
                entries.append(f"…[{MAX_LIST_ENTRIES} entry cap reached]")
                break
    except OSError as e:
        return _err(str(e))
    return _ok(path=str(args.get("path") or "."), entries=entries)


def _is_binary(chunk: bytes) -> bool:
    return b"\0" in chunk


def t_search_files(ctx: ToolContext, args: dict) -> str:
    query = str(args["query"])
    regex = bool(args.get("regex"))
    try:
        if regex:
            rx = re.compile(query)
    except re.error as e:
        return _err(f"Bad regex: {e}")
    try:
        base = _safe_path(ctx, args.get("path") or ".")
    except ToolRejected as e:
        return _err(str(e))
    hits: list[str] = []
    scanned = 0
    for root, dirs, files in os.walk(base):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS and not d.startswith(".")]
        for fname in files:
            fpath = Path(root) / fname
            try:
                if fpath.stat().st_size > 1_000_000:
                    continue
                with open(fpath, "rb") as fh:
                    chunk = fh.read(4096)
                    if _is_binary(chunk):
                        continue
                    fh.seek(0)
                    for i, line in enumerate(fh.read().decode("utf-8", "replace").splitlines(), 1):
                        scanned += 1
                        matched = rx.search(line) if regex else (query in line)
                        if matched:
                            rel = fpath.relative_to(base)
                            hits.append(f"{rel}:{i}: {line.strip()[:200]}")
                            if len(hits) >= MAX_SEARCH_RESULTS:
                                break
                    if len(hits) >= MAX_SEARCH_RESULTS:
                        break
            except OSError:
                continue
        if len(hits) >= MAX_SEARCH_RESULTS:
            break
    if not hits:
        return _ok(query=query, matches=[], note=f"no matches ({scanned} lines scanned)")
    return _ok(query=query, matches=hits[:MAX_SEARCH_RESULTS],
               note=f"{len(hits)} hits (cap {MAX_SEARCH_RESULTS})")


_BLOCK_RX = [re.compile(p) for p in _BLOCKED]


def t_run_command(ctx: ToolContext, args: dict) -> str:
    if not ctx.allow_shell:
        return _err("Shell commands are disabled in Settings.")
    command = str(args["command"]).strip()
    if not command:
        return _err("Empty command.")
    for rx in _BLOCK_RX:
        if rx.search(command):
            return _err("This command was refused by owl-agent's safety blocklist "
                        "(destructive system operation).")
    timeout = max(5, min(600, int(args.get("timeout") or ctx.shell_timeout)))

    async def _run() -> dict:
        proc = await asyncio.create_subprocess_exec(
            "/bin/bash", "-lc", command,
            cwd=str(ctx.workspace),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env={**os.environ, "OWL_WORKSPACE": str(ctx.workspace), "TERM": "dumb"},
        )
        timed_out = False
        try:
            out, err = await asyncio.wait_for(proc.communicate(), timeout=timeout)
        except asyncio.TimeoutError:
            timed_out = True
            try:
                proc.kill()
            except ProcessLookupError:
                pass
            out, err = await proc.communicate()
        cap = 8_000
        return {
            "exit_code": proc.returncode,
            "stdout": out.decode("utf-8", "replace")[:cap] + (f"\n…[stdout truncated]" if len(out) > cap else ""),
            "stderr": err.decode("utf-8", "replace")[:cap] + (f"\n…[stderr truncated]" if len(err) > cap else ""),
            "timed_out": timed_out,
        }

    # tools execute in a worker thread (via asyncio.to_thread), so spin a fresh
    # event loop for the subprocess handling here.
    import concurrent.futures
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as ex:
        fut = ex.submit(asyncio.run, _run())
        try:
            res = fut.result(timeout=timeout + 10)
        except concurrent.futures.TimeoutError:
            return _err("Command timed out at OS level.")
        except Exception as e:
            return _err(f"Command failed to start: {e}")
    return _result({"ok": res["exit_code"] == 0 and not res["timed_out"], **res})


class _TextExtract(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skip = 0
        self.title = ""

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "noscript"):
            self._skip += 1
        if tag == "title":
            self._title_on = True
        if tag in ("p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "section", "article"):
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in ("script", "style", "noscript") and self._skip:
            self._skip -= 1
        if tag == "title":
            self._title_on = False

    def handle_data(self, data):
        if getattr(self, "_title_on", False):
            self.title += data
        if not self._skip:
            self.parts.append(data)


def t_fetch_url(ctx: ToolContext, args: dict) -> str:
    if not ctx.allow_web:
        return _err("Web fetching is disabled in Settings.")
    url = str(args["url"]).strip()
    if not re.match(r"^https?://", url):
        return _err("Only http(s) URLs are supported.")
    max_chars = max(500, min(50_000, int(args.get("max_chars") or 8000)))
    try:
        r = httpx.get(url, timeout=20.0, follow_redirects=True,
                      headers={"User-Agent": "owl-agent/2.0 (+local tool)"},
                      limits=httpx.Limits(max_redirects=5))
    except httpx.HTTPError as e:
        return _err(f"Fetch failed: {type(e).__name__}: {e}")
    ctype = r.headers.get("content-type", "")
    body = r.text
    if "html" in ctype:
        p = _TextExtract()
        try:
            p.feed(body)
        except Exception:
            pass
        text = " ".join("".join(p.parts).split("\n"))
        text = re.sub(r"[ \t]+", " ", text)
        text = re.sub(r" ?\n ?", "\n", text).strip()
        title = p.title.strip()
        text = (f"[{title}]\n" if title else "") + text
    else:
        text = body
    note = "" if len(text) <= max_chars else f"\n…[truncated at {max_chars} chars]"
    return _result({"ok": r.status_code < 400, "status": r.status_code,
                    "url": str(r.url), "content_type": ctype,
                    "content": text[:max_chars] + note})


_EXECUTORS = {
    "read_file": t_read_file,
    "write_file": t_write_file,
    "edit_file": t_edit_file,
    "list_dir": t_list_dir,
    "search_files": t_search_files,
    "run_command": t_run_command,
    "fetch_url": t_fetch_url,
}


def execute_tool(ctx: ToolContext, name: str, args_json: str) -> str:
    """Parse args, validate, dispatch. Always returns a JSON result string."""
    try:
        args = json.loads(args_json or "{}")
    except json.JSONDecodeError as e:
        return _err(f"Invalid JSON arguments: {e}")
    if not isinstance(args, dict):
        return _err("Arguments must be a JSON object.")
    invalid = _validate_args(name, args)
    if invalid:
        return _err(invalid)
    fn = _EXECUTORS.get(name)
    if not fn:
        return _err(f"Unknown tool '{name}'. Available: {', '.join(TOOL_NAMES)}")
    try:
        return fn(ctx, args)
    except Exception as e:                      # last-resort guard: never kill the loop
        return _err(f"{type(e).__name__}: {e}")


def build_toolset(ctx: ToolContext) -> list[dict]:
    """Schemas for the enabled tools only."""
    enabled = set(TOOL_NAMES)
    if not ctx.allow_shell:
        enabled.discard("run_command")
    if not ctx.allow_web:
        enabled.discard("fetch_url")
    return [t for t in TOOL_SCHEMAS if t["name"] in enabled]
