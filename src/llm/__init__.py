"""LLM adapters and the factory that picks one from configuration."""

from __future__ import annotations

from ..config import Config
from ..errors import ConfigError
from .base import LLMClient, LLMResponse
from .fallback import FallbackCallback, FallbackLLMClient, is_temporary

__all__ = [
    "LLMClient",
    "LLMResponse",
    "FallbackLLMClient",
    "build_llm_client",
    "build_provider_client",
    "is_temporary",
]


def build_provider_client(config: Config, provider: str) -> LLMClient:
    """Build the adapter for one named provider.

    Raises ``ConfigError`` if that provider has no key configured.
    """
    key = config.key_for(provider)
    model = config.model_for(provider)
    if not key:
        raise ConfigError(
            f"No API key configured for provider {provider!r}.",
            user_message=f"Set {provider.upper()}_API_KEY in .env to use {provider}.",
        )
    if provider == "gemini":
        from .gemini import GeminiClient

        return GeminiClient(key, model)
    if provider == "groq":
        from .groq import GroqClient

        return GroqClient(key, model)
    if provider == "openrouter":
        from .openrouter import OpenRouterClient

        return OpenRouterClient(key, model, config.openrouter_base_url)
    raise ConfigError(f"Unknown LLM provider {provider!r}.")


def build_llm_client(
    config: Config,
    *,
    on_fallback: FallbackCallback | None = None,
) -> LLMClient:
    """Return the client the configuration selects.

    When other providers have keys and fallback is enabled, the chosen provider
    is wrapped in a ``FallbackLLMClient`` that tries the others — but only for
    temporary failures such as rate limits and upstream 5xx. A bad key or a
    malformed request still fails loudly on the first provider.

    Raises ``ConfigError`` naming the missing key when no provider is available.
    """
    provider = config.active_provider
    if not provider:
        raise ConfigError(
            "No LLM provider is configured.",
            user_message=(
                "Set GROQ_API_KEY, OPENROUTER_API_KEY or GEMINI_API_KEY in .env "
                "to enable research."
            ),
        )

    primary = build_provider_client(config, provider)
    chain: list[LLMClient] = [primary]
    for name in config.fallback_providers:
        try:
            chain.append(build_provider_client(config, name))
        except ConfigError:
            continue        # a provider without a key is simply not in the chain

    if len(chain) == 1:
        return primary
    return FallbackLLMClient(chain, on_fallback=on_fallback)
