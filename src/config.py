"""Configuration loaded from the environment and validated at startup.

Secrets live only in this object. ``Config.describe()`` returns a dict that is
safe to log or display: key values are replaced by a boolean "present" flag.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

from .errors import ConfigError

#: Where each key comes from, shown to the user when one is missing.
KEY_SOURCES: dict[str, str] = {
    "TAVILY_API_KEY": "https://app.tavily.com/home (free, 1,000 credits/month)",
    "GEMINI_API_KEY": "https://aistudio.google.com/apikey (free tier)",
    "GROQ_API_KEY": "https://console.groq.com/keys (free tier)",
    "OPENROUTER_API_KEY": "https://openrouter.ai/keys (free models available)",
}

#: Providers in the order they are tried when falling back.
PROVIDER_ORDER: tuple[str, ...] = ("groq", "openrouter", "gemini")

_SECRET_SUFFIXES = ("_KEY", "_TOKEN", "_SECRET", "_PASSWORD")


def _int_env(name: str, default: int) -> int:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError as exc:
        raise ConfigError(f"{name} must be an integer, got {raw!r}") from exc


def _bool_env(name: str, default: bool) -> bool:
    raw = os.getenv(name, "").strip().lower()
    if not raw:
        return default
    if raw in ("1", "true", "yes", "on"):
        return True
    if raw in ("0", "false", "no", "off"):
        return False
    raise ConfigError(f"{name} must be true or false, got {raw!r}")


def _float_env(name: str, default: float) -> float:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        return float(raw)
    except ValueError as exc:
        raise ConfigError(f"{name} must be a number, got {raw!r}") from exc


@dataclass(frozen=True)
class Config:
    """Validated runtime configuration."""

    tavily_api_key: str = ""
    gemini_api_key: str = ""
    groq_api_key: str = ""
    openrouter_api_key: str = ""
    llm_provider: str = ""
    gemini_model: str = "gemini-3.5-flash"
    groq_model: str = "openai/gpt-oss-120b"
    #: Verified with a real call on 2026-12-02: zero-priced, 1M context, and it
    #: supports ``response_format``, which the planner's JSON mode needs.
    #: ``google/gemma-4-31b-it:free`` was the first choice and is equally
    #: suitable, but every Gemma free endpoint was returning "temporarily
    #: rate-limited upstream" at the time of testing, so the default is a model
    #: that was observed actually answering.
    openrouter_model: str = "nvidia/nemotron-3.5-super-vl:free"
    openrouter_base_url: str = "https://openrouter.ai/api/v1"
    #: Try the other configured providers when one is temporarily unavailable.
    enable_provider_fallback: bool = True

    max_results_per_query: int = 5
    max_sources_total: int = 8
    fetch_concurrency: int = 5
    fetch_timeout_seconds: float = 10.0
    pipeline_deadline_seconds: float = 120.0
    max_content_tokens: int = 5_000
    #: Output budget for the synthesis call. The full 8-section answer needs
    #: room: a verbose model cut off mid-sentence at 4,096 on 2026-12-02.
    max_output_tokens: int = 8_000
    #: Per-request/per-minute token ceiling of the LLM provider. Verified for
    #: the Groq free tier on 2026-12-02: 8,000 tokens per minute.
    provider_token_limit: int = 8_000
    #: Tokens held back for the model's own answer. Derived from the Phase 2
    #: batch: the largest completion observed was 2,564 tokens and the largest
    #: prompt overhead above the content estimate was 471, so 3,200 leaves
    #: margin above both.
    output_reserve_tokens: int = 3_200
    max_queries: int = 5

    log_dir: Path = field(default_factory=lambda: Path("logs"))

    # ----------------------------------------------------------------- load
    @classmethod
    def load(cls, *, env_file: str | os.PathLike[str] | None = ".env") -> "Config":
        """Read the environment (and ``.env`` if present) and validate it."""
        if env_file is not None and Path(env_file).exists():
            load_dotenv(env_file, override=False)

        provider = os.getenv("LLM_PROVIDER", "").strip().lower()
        if provider not in ("", *PROVIDER_ORDER):
            raise ConfigError(
                f"LLM_PROVIDER must be one of {', '.join(PROVIDER_ORDER)}, "
                f"got {provider!r}"
            )

        cfg = cls(
            tavily_api_key=os.getenv("TAVILY_API_KEY", "").strip(),
            gemini_api_key=os.getenv("GEMINI_API_KEY", "").strip(),
            groq_api_key=os.getenv("GROQ_API_KEY", "").strip(),
            openrouter_api_key=os.getenv("OPENROUTER_API_KEY", "").strip(),
            llm_provider=provider,
            gemini_model=os.getenv("GEMINI_MODEL", "").strip() or "gemini-3.5-flash",
            groq_model=os.getenv("GROQ_MODEL", "").strip() or "openai/gpt-oss-120b",
            openrouter_model=(
                os.getenv("OPENROUTER_MODEL", "").strip() or "nvidia/nemotron-3.5-super-vl:free"
            ),
            openrouter_base_url=(
                os.getenv("OPENROUTER_BASE_URL", "").strip()
                or "https://openrouter.ai/api/v1"
            ),
            enable_provider_fallback=_bool_env("ENABLE_PROVIDER_FALLBACK", True),
            max_results_per_query=_int_env("MAX_RESULTS_PER_QUERY", 5),
            max_sources_total=_int_env("MAX_SOURCES_TOTAL", 8),
            fetch_concurrency=_int_env("FETCH_CONCURRENCY", 5),
            fetch_timeout_seconds=_float_env("FETCH_TIMEOUT_SECONDS", 10.0),
            pipeline_deadline_seconds=_float_env("PIPELINE_DEADLINE_SECONDS", 120.0),
            max_content_tokens=_int_env("MAX_CONTENT_TOKENS", 5_000),
            max_output_tokens=_int_env("MAX_OUTPUT_TOKENS", 8_000),
            provider_token_limit=_int_env("PROVIDER_TOKEN_LIMIT", 8_000),
            output_reserve_tokens=_int_env("OUTPUT_RESERVE_TOKENS", 3_200),
            log_dir=Path(os.getenv("LOG_DIR", "").strip() or "logs"),
        )
        cfg.validate_bounds()
        return cfg

    def validate_bounds(self) -> None:
        """Raise ``ConfigError`` if any numeric setting is nonsensical."""
        checks = {
            "MAX_RESULTS_PER_QUERY": (self.max_results_per_query, 1, 20),
            "MAX_SOURCES_TOTAL": (self.max_sources_total, 1, 30),
            "FETCH_CONCURRENCY": (self.fetch_concurrency, 1, 20),
            "MAX_CONTENT_TOKENS": (self.max_content_tokens, 500, 500_000),
        }
        for name, (value, low, high) in checks.items():
            if not low <= value <= high:
                raise ConfigError(f"{name} must be between {low} and {high}, got {value}")
        if self.fetch_timeout_seconds <= 0:
            raise ConfigError("FETCH_TIMEOUT_SECONDS must be positive")
        if self.pipeline_deadline_seconds <= self.fetch_timeout_seconds:
            raise ConfigError(
                "PIPELINE_DEADLINE_SECONDS must be greater than FETCH_TIMEOUT_SECONDS"
            )

    # ------------------------------------------------------------- provider
    def key_for(self, provider: str) -> str:
        """The API key configured for ``provider``, or ``""``."""
        return {
            "gemini": self.gemini_api_key,
            "groq": self.groq_api_key,
            "openrouter": self.openrouter_api_key,
        }.get(provider, "")

    def model_for(self, provider: str) -> str:
        """The model ID configured for ``provider``, or ``""``."""
        return {
            "gemini": self.gemini_model,
            "groq": self.groq_model,
            "openrouter": self.openrouter_model,
        }.get(provider, "")

    @property
    def available_providers(self) -> list[str]:
        """Every provider that has a key, in fallback order."""
        return [p for p in PROVIDER_ORDER if self.key_for(p)]

    @property
    def active_provider(self) -> str:
        """Which LLM provider will be used, or ``""`` if none is available."""
        if self.llm_provider:
            return self.llm_provider if self.key_for(self.llm_provider) else ""
        # No explicit choice: take the first configured provider in
        # PROVIDER_ORDER. Groq leads because it was verified fastest on
        # 2026-12-02, while the Gemini free endpoint was returning 503s.
        return self.available_providers[0] if self.available_providers else ""

    @property
    def fallback_providers(self) -> list[str]:
        """Providers tried after the active one, in order. Empty if disabled."""
        if not self.enable_provider_fallback:
            return []
        return [p for p in self.available_providers if p != self.active_provider]

    @property
    def active_model(self) -> str:
        """Model ID that will be used, or ``""`` if no provider is available."""
        return self.model_for(self.active_provider)

    def missing_keys(self) -> list[str]:
        """Names of the keys that must be supplied before a run can happen."""
        missing: list[str] = []
        if not self.tavily_api_key:
            missing.append("TAVILY_API_KEY")
        if not self.active_provider:
            if self.llm_provider:
                missing.append(f"{self.llm_provider.upper()}_API_KEY")
            else:
                missing.append("GROQ_API_KEY, OPENROUTER_API_KEY or GEMINI_API_KEY")
        return missing

    @property
    def is_runnable(self) -> bool:
        """True when a real research run is possible."""
        return not self.missing_keys()

    def require_runnable(self) -> None:
        """Raise ``ConfigError`` naming the missing keys and where to get them."""
        missing = self.missing_keys()
        if missing:
            hints = "; ".join(
                f"{name}: {KEY_SOURCES.get(name.split(' or ')[0], 'see .env.example')}"
                for name in missing
            )
            raise ConfigError(
                f"Missing configuration: {', '.join(missing)}",
                user_message=f"Missing API key(s): {', '.join(missing)}. Get them at {hints}",
            )

    # -------------------------------------------------------------- display
    def describe(self) -> dict[str, object]:
        """A log/display-safe view of the configuration. Contains no secrets."""
        return {
            "llm_provider": self.active_provider or "none",
            "llm_model": self.active_model or "none",
            "fallback_providers": self.fallback_providers,
            "tavily_api_key_present": bool(self.tavily_api_key),
            "gemini_api_key_present": bool(self.gemini_api_key),
            "groq_api_key_present": bool(self.groq_api_key),
            "openrouter_api_key_present": bool(self.openrouter_api_key),
            "max_results_per_query": self.max_results_per_query,
            "max_sources_total": self.max_sources_total,
            "fetch_concurrency": self.fetch_concurrency,
            "fetch_timeout_seconds": self.fetch_timeout_seconds,
            "pipeline_deadline_seconds": self.pipeline_deadline_seconds,
            "max_content_tokens": self.max_content_tokens,
            "max_output_tokens": self.max_output_tokens,
            "effective_content_budget": self.effective_content_budget,
            "provider_token_limit": self.provider_token_limit,
            "log_dir": str(self.log_dir),
        }

    @property
    def effective_content_budget(self) -> int:
        """Content tokens that actually fit inside the provider's ceiling.

        ``MAX_CONTENT_TOKENS`` is what the operator asked for; this is what the
        provider will accept once the answer's own tokens are reserved. The
        Phase 2 batch failed 2 runs with HTTP 413 because only the former was
        enforced.
        """
        headroom = self.provider_token_limit - self.output_reserve_tokens
        return max(500, min(self.max_content_tokens, headroom))

    @property
    def runs_dir(self) -> Path:
        return self.log_dir / "runs"


def is_secret_env_name(name: str) -> bool:
    """True if an environment variable name looks like a credential."""
    upper = name.upper()
    return any(upper.endswith(suffix) for suffix in _SECRET_SUFFIXES)
