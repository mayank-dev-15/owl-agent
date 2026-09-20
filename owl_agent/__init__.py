"""owl-agent — a private, local-first, agentic AI assistant.

Bring your own API key (OpenAI, Anthropic, Gemini, OpenRouter, Groq, DeepSeek,
Together) or run fully local with Ollama / LM Studio. Tools: files, shell,
search, web fetch — all confined to your workspace.
"""
__version__ = "2.0.0"

from .config import Config, load_config, save_config  # noqa: F401
