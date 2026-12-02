"""LLM adapters and the factory that picks one from configuration."""

from __future__ import annotations

from ..config import Config
from ..errors import ConfigError
from .base import LLMClient, LLMResponse

__all__ = ["LLMClient", "LLMResponse", "build_llm_client"]


def build_llm_client(config: Config) -> LLMClient:
    """Return the adapter the configuration selects.

    Raises ``ConfigError`` naming the missing key when no provider is available.
    """
    provider = config.active_provider
    if provider == "gemini":
        from .gemini import GeminiClient

        return GeminiClient(config.gemini_api_key, config.gemini_model)
    if provider == "groq":
        from .groq import GroqClient

        return GroqClient(config.groq_api_key, config.groq_model)
    raise ConfigError(
        "No LLM provider is configured.",
        user_message="Set GEMINI_API_KEY or GROQ_API_KEY in .env to enable research.",
    )
