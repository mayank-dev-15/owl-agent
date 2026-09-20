from click.testing import CliRunner

from owl_agent.cli import main


def test_help():
    r = CliRunner().invoke(main, ["--help"])
    assert r.exit_code == 0
    assert "Owl Agent" in r.output


def test_status():
    r = CliRunner().invoke(main, ["status"])
    assert r.exit_code == 0
    assert "ready" in r.output


def test_version():
    r = CliRunner().invoke(main, ["--version"])
    assert r.exit_code == 0


def test_keys_list():
    r = CliRunner().invoke(main, ["keys", "list"])
    assert r.exit_code == 0
    for pid in ("openai", "anthropic", "gemini", "ollama", "mock"):
        assert pid in r.output
