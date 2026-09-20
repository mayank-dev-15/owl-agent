"""owl-agent command line interface."""
from __future__ import annotations

import asyncio
import sys
import webbrowser
from typing import Optional

import click
from rich.console import Console
from rich.markdown import Markdown
from rich.panel import Panel
from rich.table import Table

from . import __version__
from .config import Config, load_config, save_config
from .providers import ProviderError, all_infos, create_provider

console = Console()


@click.group()
@click.version_option(__version__, prog_name="owl-agent")
@click.option("--verbose", "-v", is_flag=True, help="Verbose logging.")
@click.pass_context
def main(ctx, verbose):
    """🦉 Owl Agent — a private, local-first AI agent with tools.

    Bring your own API key (OpenAI, Anthropic, Gemini, OpenRouter, Groq,
    DeepSeek, Together) or run fully local with Ollama / LM Studio.
    """
    import logging
    logging.basicConfig(level=logging.DEBUG if verbose else logging.WARNING)
    ctx.ensure_object(dict)
    ctx.obj["verbose"] = verbose


@main.command()
def status():
    """Show owl-agent status."""
    cfg = load_config()
    table = Table(show_header=False, box=None, pad_edge=False)
    table.add_row("[green]owl-agent[/green] v" + __version__, "ready")
    active = next((p for p in all_infos() if p["id"] == cfg.provider), None)
    model = cfg.model or (active["default_model"] if active else "")
    key_state = "[green]set[/green]" if cfg.has_key(cfg.provider) else "[yellow]not set[/yellow]"
    table.add_row("provider", f"{active['name'] if active else cfg.provider} · {model}")
    table.add_row("api key", key_state)
    console.print(table)
    if not cfg.has_key(cfg.provider) and active and active["requires_key"]:
        console.print("[dim]→ run:[/dim] owl-agent keys set " + cfg.provider +
                      "   [dim]or open the UI:[/dim] owl-agent ui")


@main.command()
@click.option("--host", default="127.0.0.1", show_default=True, help="Bind address.")
@click.option("--port", default=8737, show_default=True, type=int, help="Port.")
@click.option("--workspace", "-w", default=None, help="Workspace root for tools (default: cwd).")
@click.option("--no-open", is_flag=True, help="Don't open the browser automatically.")
def ui(host, port, workspace, no_open):
    """Launch the local web UI."""
    import uvicorn
    from .server import create_app
    from pathlib import Path

    ws = Path(workspace or ".").expanduser().resolve()
    app = create_app(workspace=str(ws))
    url = f"http://{'localhost' if host in ('0.0.0.0', '127.0.0.1') else host}:{port}"
    console.print(Panel(
        f"[bold]🦉 Owl Agent[/bold] v{__version__}\n"
        f"[green]➜[/green] {url}\n\n"
        f"[dim]workspace:[/dim] {ws}\n"
        f"[dim]keys live in:[/dim] ~/.owl-agent/config.json (never leaves your machine)",
        title="local web ui", border_style="yellow"))
    if not no_open and host != "0.0.0.0":
        try:
            webbrowser.open(url)
        except Exception:
            pass
    uvicorn.run(app, host=host, port=port, log_level="warning")


@main.group()
def keys():
    """Manage your API keys (stored locally, chmod 600)."""


@keys.command("set")
@click.argument("provider")
@click.argument("key", required=False)
def keys_set(provider: str, key: Optional[str]):
    """Store an API key for PROVIDER (prompted, hidden input)."""
    known = {p["id"] for p in all_infos()}
    if provider not in known:
        console.print(f"[red]Unknown provider '{provider}'.[/red] Known: {', '.join(sorted(known))}")
        raise SystemExit(1)
    if not key:
        key = click.prompt(f"API key for {provider}", hide_input=True)
    cfg = load_config()
    cfg.set_key(provider, key)
    save_config(cfg)
    console.print(f"[green]✔[/green] key for [bold]{provider}[/bold] saved "
                  f"({cfg.mask(cfg.get_key(provider))}) in ~/.owl-agent/config.json")


@keys.command("list")
def keys_list():
    """List providers and whether a key is stored."""
    cfg = load_config()
    table = Table(title="Providers", header_style="bold")
    table.add_column("provider")
    table.add_column("key", justify="center")
    table.add_column("default model")
    table.add_column("kind")
    for p in all_infos():
        has = cfg.has_key(p["id"])
        key = "[green]✔ set[/green]" if has else ("[dim]—[/dim]" if not p["requires_key"] else "[yellow]missing[/yellow]")
        table.add_row(p["id"], key, p["default_model"], "local" if p["local"] else "cloud")
    console.print(table)


@keys.command("remove")
@click.argument("provider")
def keys_remove(provider: str):
    """Remove the stored key for PROVIDER."""
    cfg = load_config()
    cfg.set_key(provider, "")
    save_config(cfg)
    console.print(f"[green]✔[/green] key for {provider} removed")


@main.command()
@click.argument("provider", required=False)
def models(provider: Optional[str]):
    """List models available to PROVIDER (defaults to active)."""
    cfg = load_config()
    pid = provider or cfg.provider

    async def run():
        prov = create_provider(pid, api_key=cfg.get_key(pid))
        try:
            return await prov.list_models()
        finally:
            await prov.close()

    try:
        items = asyncio.run(run())
    except ProviderError as e:
        console.print(f"[red]{e}[/red]\n[dim]{e.hint}[/dim]")
        raise SystemExit(1)
    for m in items:
        console.print("• " + m)
    console.print(f"[dim]{len(items)} models via {pid}[/dim]")


@main.command()
@click.argument("task")
@click.option("--provider", "-p", default=None, help="Provider override.")
@click.option("--model", "-m", default=None, help="Model override.")
@click.option("--workspace", "-w", default=None, help="Workspace root (default: cwd).")
@click.option("--max-steps", default=None, type=int, help="Agent step limit.")
def run(task: str, provider: Optional[str], model: Optional[str],
        workspace: Optional[str], max_steps: Optional[int]):
    """Run a one-shot agent TASK in the terminal."""
    from pathlib import Path
    from .agent import Agent
    from .tools import ToolContext

    cfg = load_config()
    cfg.provider = provider or cfg.provider
    if not model and not cfg.model:
        info = next((p for p in all_infos() if p["id"] == cfg.provider), None)
        cfg.model = info["default_model"] if info else cfg.model
    model = model or cfg.model
    if not cfg.has_key(cfg.provider) and cfg.provider not in ("ollama", "lmstudio", "mock"):
        console.print(f"[red]No API key for {cfg.provider}.[/red] Run: [bold]owl-agent keys set {cfg.provider}[/bold]")
        raise SystemExit(1)

    ws = Path(workspace or ".").expanduser().resolve()
    ctx_tools = ToolContext(workspace=ws, allow_shell=cfg.tools.allow_shell,
                            allow_web=cfg.tools.enable_web,
                            shell_timeout=cfg.tools.shell_timeout)
    provider_obj = create_provider(cfg.provider, api_key=cfg.get_key(cfg.provider))
    params = cfg.params.model_dump()
    if max_steps:
        params["max_steps"] = max_steps

    console.print(Panel(f"[dim]{task}[/dim]", title=f"🦉 {cfg.provider} · {model} · {ws}",
                        border_style="yellow"))

    async def on_step():
        pass

    def emit(ev: dict):
        t = ev.get("type")
        if t == "delta":
            print(ev["text"], end="", flush=True)
        elif t == "step":
            console.print()
        elif t == "tool_call":
            console.print(f"\n[cyan]🔧 {ev['name']}[/cyan]", end=" ")
        elif t == "tool_ready":
            console.print("[dim]running…[/dim]")
        elif t == "tool_result":
            mark = "[green]✔[/green]" if ev.get("ok") else "[red]✘[/red]"
            preview = str(ev.get("result", "")).replace("\n", " ")[:160]
            console.print(f"  {mark} [dim]{preview}[/dim]")
        elif t == "notice":
            console.print(f"[blue]ℹ {ev['message']}[/blue]")
        elif t == "error":
            console.print(f"\n[red]✖ {ev['message']}[/red]\n[dim]{ev.get('hint', '')}[/dim]")
        elif t == "done" and not ev.get("stopped"):
            console.print(f"\n[dim]— {ev.get('steps')} steps · "
                          f"{ev.get('elapsed_ms', 0) / 1000:.1f}s · "
                          f"{ev.get('usage', {}).get('completion', 0)} tokens —[/dim]")

    async def go():
        from .providers import Msg
        agent = Agent(provider_obj, model, ctx_tools, params, emit)
        try:
            return await agent.run([Msg(role="user", content=task)])
        finally:
            await provider_obj.close()

    try:
        asyncio.run(go())
    except KeyboardInterrupt:
        console.print("\n[yellow]interrupted[/yellow]")


@main.command()
@click.option("--provider", "-p", default=None)
@click.option("--model", "-m", default=None)
def chat(provider: Optional[str], model: Optional[str]):
    """Interactive terminal chat (streaming)."""
    from pathlib import Path
    from .agent import Agent
    from .session import Session, SessionStore
    from .tools import ToolContext

    cfg = load_config()
    cfg.provider = provider or cfg.provider
    info = next((p for p in all_infos() if p["id"] == cfg.provider), None)
    model = model or cfg.model or (info["default_model"] if info else "")
    if not cfg.has_key(cfg.provider) and cfg.provider not in ("ollama", "lmstudio", "mock"):
        console.print(f"[red]No API key for {cfg.provider}.[/red] Run: [bold]owl-agent keys set {cfg.provider}[/bold]")
        raise SystemExit(1)

    store = SessionStore(_sessions_dir())
    session = store.new(provider=cfg.provider, model=model)
    ctx_tools = ToolContext(workspace=Path.cwd().resolve(),
                            allow_shell=cfg.tools.allow_shell,
                            allow_web=cfg.tools.enable_web,
                            shell_timeout=cfg.tools.shell_timeout)
    provider_obj = create_provider(cfg.provider, api_key=cfg.get_key(cfg.provider))
    console.print(f"[bold]🦉 owl-agent chat[/bold] [dim]· {cfg.provider} · {model}\n"
                  f"type your message — /new new session, /exit quits[/dim]\n")

    def emit(ev: dict):
        t = ev.get("type")
        if t == "delta":
            print(ev["text"], end="", flush=True)
        elif t == "step" and ev["step"] > 1:
            console.print()
        elif t == "tool_call":
            console.print(f"\n[cyan]🔧 {ev['name']}[/cyan]")
        elif t == "tool_result":
            mark = "[green]✔[/green]" if ev.get("ok") else "[red]✘[/red]"
            console.print(f"  {mark} [dim]{str(ev.get('result', ''))[:120]}[/dim]")
        elif t == "error":
            console.print(f"\n[red]✖ {ev['message']}[/red]\n[dim]{ev.get('hint', '')}[/dim]")
        elif t == "done":
            console.print("\n")

    async def agent_turn(text: str):
        from .providers import Msg
        session.messages.append(Msg(role="user", content=text))
        agent = Agent(provider_obj, model, ctx_tools, cfg.params.model_dump(), emit)
        try:
            result = await agent.run(session.messages)
            session.messages.extend(result.new_messages)
            store.save(session)
        except KeyboardInterrupt:
            console.print("\n[yellow]stopped[/yellow]")

    while True:
        try:
            text = console.input("[bold yellow]you ›[/bold yellow] ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if not text:
            continue
        if text in ("/exit", "/quit", "exit", "quit"):
            break
        if text == "/new":
            session = store.new(provider=cfg.provider, model=model)
            console.print("[green]started a new session[/green]")
            continue
        asyncio.run(agent_turn(text))
    asyncio.run(provider_obj.close())
    console.print("[dim]bye 🦉[/dim]")


def _msg(role: str, content: str):
    from .providers import Msg
    return Msg(role=role, content=content)


def _sessions_dir():
    from .config import SESSIONS_DIR
    return SESSIONS_DIR


if __name__ == "__main__":
    main()
