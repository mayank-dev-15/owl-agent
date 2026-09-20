"""Provider registry — everything owl-agent can talk to."""
from __future__ import annotations

from typing import Optional

from .base import Msg, Provider, ProviderError, ProviderInfo, StreamEvent, Usage  # noqa: F401
from .anthropic import AnthropicProvider
from .gemini import GeminiProvider
from .mock import MockProvider
from .openai_compat import OpenAICompatProvider

REGISTRY: dict[str, dict] = {
    "openai": {
        "cls": OpenAICompatProvider,
        "name": "OpenAI",
        "base_url": "https://api.openai.com/v1",
        "default_model": "gpt-4o-mini",
        "models_hint": ["gpt-4o-mini", "gpt-4o", "gpt-4.1", "gpt-4.1-mini", "o4-mini"],
        "requires_key": True, "local": False,
        "key_url": "https://platform.openai.com/api-keys",
        "docs_url": "https://platform.openai.com/docs",
    },
    "anthropic": {
        "cls": AnthropicProvider,
        "name": "Anthropic",
        "base_url": "https://api.anthropic.com/v1",
        "default_model": "claude-sonnet-4-20250514",
        "models_hint": ["claude-sonnet-4-20250514", "claude-opus-4-20250514",
                        "claude-3-5-haiku-20241022"],
        "requires_key": True, "local": False,
        "key_url": "https://console.anthropic.com/settings/keys",
        "docs_url": "https://docs.anthropic.com",
    },
    "gemini": {
        "cls": GeminiProvider,
        "name": "Google Gemini",
        "base_url": "https://generativelanguage.googleapis.com/v1beta",
        "default_model": "gemini-2.0-flash",
        "models_hint": ["gemini-2.0-flash", "gemini-2.5-flash", "gemini-2.5-pro"],
        "requires_key": True, "local": False,
        "key_url": "https://aistudio.google.com/app/apikey",
        "docs_url": "https://ai.google.dev/docs",
    },
    "openrouter": {
        "cls": OpenAICompatProvider,
        "name": "OpenRouter",
        "base_url": "https://openrouter.ai/api/v1",
        "default_model": "openrouter/auto",
        "models_hint": ["openrouter/auto", "anthropic/claude-sonnet-4", "openai/gpt-4o",
                        "google/gemini-2.0-flash-001", "meta-llama/llama-3.3-70b-instruct"],
        "requires_key": True, "local": False,
        "key_url": "https://openrouter.ai/keys",
        "docs_url": "https://openrouter.ai/docs",
    },
    "groq": {
        "cls": OpenAICompatProvider,
        "name": "Groq",
        "base_url": "https://api.groq.com/openai/v1",
        "default_model": "llama-3.3-70b-versatile",
        "models_hint": ["llama-3.3-70b-versatile", "llama-3.1-8b-instant", "mixtral-8x7b-32768"],
        "requires_key": True, "local": False,
        "key_url": "https://console.groq.com/keys",
        "docs_url": "https://console.groq.com/docs",
    },
    "deepseek": {
        "cls": OpenAICompatProvider,
        "name": "DeepSeek",
        "base_url": "https://api.deepseek.com/v1",
        "default_model": "deepseek-chat",
        "models_hint": ["deepseek-chat", "deepseek-reasoner"],
        "requires_key": True, "local": False,
        "key_url": "https://platform.deepseek.com/api_keys",
        "docs_url": "https://api-docs.deepseek.com",
    },
    "together": {
        "cls": OpenAICompatProvider,
        "name": "Together AI",
        "base_url": "https://api.together.xyz/v1",
        "default_model": "meta-llama/Llama-3.3-70B-Instruct-Turbo",
        "models_hint": ["meta-llama/Llama-3.3-70B-Instruct-Turbo",
                        "Qwen/Qwen2.5-72B-Instruct-Turbo"],
        "requires_key": True, "local": False,
        "key_url": "https://api.together.ai/settings/api-keys",
        "docs_url": "https://docs.together.ai",
    },
    "ollama": {
        "cls": OpenAICompatProvider,
        "name": "Ollama (local)",
        "base_url": "http://localhost:11434/v1",
        "default_model": "llama3.2",
        "models_hint": ["llama3.2", "qwen2.5", "mistral", "phi4"],
        "requires_key": False, "local": True,
        "key_url": "https://ollama.com/download",
        "docs_url": "https://github.com/ollama/ollama",
    },
    "lmstudio": {
        "cls": OpenAICompatProvider,
        "name": "LM Studio (local)",
        "base_url": "http://localhost:1234/v1",
        "default_model": "local-model",
        "models_hint": ["local-model"],
        "requires_key": False, "local": True,
        "key_url": "https://lmstudio.ai/",
        "docs_url": "https://lmstudio.ai/docs",
    },
    "mock": {
        "cls": MockProvider,
        "name": "Mock (offline demo)",
        "base_url": "",
        "default_model": "owl-mock-1",
        "models_hint": ["owl-mock-1"],
        "requires_key": False, "local": True,
        "key_url": "", "docs_url": "",
    },
}


def provider_info(pid: str) -> Optional[dict]:
    return REGISTRY.get(pid)


def all_infos() -> list[dict]:
    """Registry metadata for the UI, ordered cloud-first then local."""
    items = list(REGISTRY.items())
    items.sort(key=lambda kv: (kv[1]["local"], kv[0]))
    out = []
    for pid, p in items:
        out.append({
            "id": pid, "name": p["name"], "default_model": p["default_model"],
            "models_hint": p["models_hint"], "requires_key": p["requires_key"],
            "local": p["local"], "key_url": p["key_url"], "docs_url": p["docs_url"],
            "base_url": p["base_url"],
        })
    return out


def create_provider(pid: str, api_key: str = "", base_url: str = "",
                    script: list[dict] | None = None) -> Provider:
    if pid not in REGISTRY:
        raise ProviderError(pid, "other", f"Unknown provider '{pid}'.")
    meta = REGISTRY[pid]
    kwargs: dict = {"api_key": api_key}
    if base_url:
        kwargs["base_url"] = base_url
    if meta["cls"] is MockProvider:
        kwargs["script"] = script
    prov = meta["cls"](**kwargs)
    prov.info = ProviderInfo(
        id=pid, name=meta["name"], default_model=meta["default_model"],
        models_hint=list(meta["models_hint"]), requires_key=meta["requires_key"],
        local=meta["local"], key_url=meta["key_url"], docs_url=meta["docs_url"])
    return prov
