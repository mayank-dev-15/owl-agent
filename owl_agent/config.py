"""Local configuration and API-key storage for owl-agent.

Everything lives in ``~/.owl-agent/config.json`` (chmod 600). API keys are
sent *only* to the provider endpoint you configure — never to any other
service. Keys can also come from well-known environment variables.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Optional

from pydantic import BaseModel, Field

VERSION = "2.0.0"

CONFIG_DIR = Path(os.environ.get("OWL_AGENT_HOME", str(Path.home() / ".owl-agent")))
CONFIG_FILE = CONFIG_DIR / "config.json"
SESSIONS_DIR = CONFIG_DIR / "sessions"

#: provider id -> environment variable(s) checked when no stored key exists
ENV_KEYS: dict[str, list[str]] = {
    "openai": ["OPENAI_API_KEY"],
    "anthropic": ["ANTHROPIC_API_KEY"],
    "gemini": ["GEMINI_API_KEY", "GOOGLE_API_KEY"],
    "openrouter": ["OPENROUTER_API_KEY"],
    "groq": ["GROQ_API_KEY"],
    "deepseek": ["DEEPSEEK_API_KEY"],
    "together": ["TOGETHER_API_KEY"],
    "ollama": [],
    "lmstudio": [],
    "mock": [],
}


class ToolSettings(BaseModel):
    allow_shell: bool = True          # permit the run_command tool at all
    auto_approve: bool = True         # run tools without per-call confirmation
    shell_timeout: int = Field(default=60, ge=5, le=600)
    enable_web: bool = True           # permit the fetch_url tool


class GenParams(BaseModel):
    temperature: float = Field(default=0.7, ge=0.0, le=2.0)
    max_tokens: int = Field(default=4096, ge=256, le=200_000)
    max_steps: int = Field(default=25, ge=1, le=100)


class Config(BaseModel):
    provider: str = "openai"
    model: str = ""                   # empty -> provider default
    params: GenParams = Field(default_factory=GenParams)
    tools: ToolSettings = Field(default_factory=ToolSettings)
    api_keys: dict[str, str] = Field(default_factory=dict)
    workspace: Optional[str] = None   # resolved at server startup if unset

    # ------------------------------------------------------------- keys ----
    def get_key(self, provider: str) -> str:
        """Stored key if present, otherwise the provider's env variable."""
        key = self.api_keys.get(provider, "").strip()
        if key:
            return key
        for env in ENV_KEYS.get(provider, []):
            val = os.environ.get(env, "").strip()
            if val:
                return val
        return ""

    def set_key(self, provider: str, key: str) -> None:
        key = key.strip()
        if not key:
            self.api_keys.pop(provider, None)
        else:
            self.api_keys[provider] = key

    def has_key(self, provider: str) -> bool:
        return bool(self.get_key(provider))

    @staticmethod
    def mask(key: str) -> str:
        if not key:
            return ""
        if len(key) <= 8:
            return key[:2] + "…" + key[-2:]
        return key[:5] + "…" + key[-4:]


def load_config() -> Config:
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    SESSIONS_DIR.mkdir(parents=True, exist_ok=True)
    if CONFIG_FILE.exists():
        try:
            data = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
            return Config.model_validate(data)
        except Exception:
            # never crash the app over a corrupt config — start fresh but keep backup
            try:
                CONFIG_FILE.rename(CONFIG_FILE.with_suffix(".json.bak"))
            except OSError:
                pass
    return Config()


def save_config(cfg: Config) -> None:
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    tmp = CONFIG_FILE.with_suffix(".json.tmp")
    tmp.write_text(cfg.model_dump_json(indent=2), encoding="utf-8")
    tmp.replace(CONFIG_FILE)
    try:
        CONFIG_FILE.chmod(0o600)  # owner read/write only — it holds API keys
    except OSError:
        pass
