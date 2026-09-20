from owl_agent.config import Config, load_config, save_config


def test_roundtrip():
    cfg = load_config()
    cfg.provider = "anthropic"
    cfg.model = "claude-sonnet-4-20250514"
    cfg.set_key("anthropic", "sk-ant-test-123456789")
    save_config(cfg)

    cfg2 = load_config()
    assert cfg2.provider == "anthropic"
    assert cfg2.get_key("anthropic") == "sk-ant-test-123456789"
    assert cfg2.has_key("anthropic")
    assert cfg2.api_keys["anthropic"] == "sk-ant-test-123456789"


def test_env_fallback(monkeypatch):
    cfg = load_config()
    monkeypatch.setenv("OPENAI_API_KEY", "sk-env-123")
    assert cfg.get_key("openai") == "sk-env-123"
    monkeypatch.delenv("OPENAI_API_KEY")
    cfg.set_key("openai", "")
    assert cfg.get_key("openai") == ""


def test_gemini_double_env(monkeypatch):
    cfg = Config()
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setenv("GOOGLE_API_KEY", "g-abc")
    assert cfg.get_key("gemini") == "g-abc"


def test_mask():
    assert Config.mask("sk-1234567890abcdef") == "sk-12…cdef"
    assert Config.mask("") == ""
    assert Config.mask("short") == "sh…rt"


def test_corrupt_config_recovered():
    save_config(Config())
    from owl_agent.config import CONFIG_FILE
    CONFIG_FILE.write_text("{not json", encoding="utf-8")
    cfg = load_config()  # must not raise
    assert cfg.provider in ("openai", "mock", "anthropic")
