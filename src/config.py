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
}

_SECRET_SUFFIXES = ("_KEY", "_TOKEN", "_SECRET", "_PASSWORD")


def _int_env(name: str, default: int) -> int:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError as exc:
        raise ConfigError(f"{name} must be an integer, got {raw!r}") from exc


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
    llm_provider: str = ""
    gemini_model: str = "gemini-3.5-flash"
    groq_model: str = "openai/gpt-oss-120b"

    max_results_per_query: int = 5
    max_sources_total: int = 8
    fetch_concurrency: int = 5
    fetch_timeout_seconds: float = 10.0
    pipeline_deadline_seconds: float = 120.0
    max_content_tokens: int = 5_000
    max_queries: int = 5

    log_dir: Path = field(default_factory=lambda: Path("logs"))

    # ----------------------------------------------------------------- load
    @classmethod
    def load(cls, *, env_file: str | os.PathLike[str] | None = ".env") -> "Config":
        """Read the environment (and ``.env`` if present) and validate it."""
        if env_file is not None and Path(env_file).exists():
            load_dotenv(env_file, override=False)

        provider = os.getenv("LLM_PROVIDER", "").strip().lower()
        if provider not in ("", "gemini", "groq"):
            raise ConfigError(
                f"LLM_PROVIDER must be 'gemini' or 'groq', got {provider!r}"
            )

        cfg = cls(
            tavily_api_key=os.getenv("TAVILY_API_KEY", "").strip(),
            gemini_api_key=os.getenv("GEMINI_API_KEY", "").strip(),
            groq_api_key=os.getenv("GROQ_API_KEY", "").strip(),
            llm_provider=provider,
            gemini_model=os.getenv("GEMINI_MODEL", "").strip() or "gemini-3.5-flash",
            groq_model=os.getenv("GROQ_MODEL", "").strip() or "openai/gpt-oss-120b",
            max_results_per_query=_int_env("MAX_RESULTS_PER_QUERY", 5),
            max_sources_total=_int_env("MAX_SOURCES_TOTAL", 8),
            fetch_concurrency=_int_env("FETCH_CONCURRENCY", 5),
            fetch_timeout_seconds=_float_env("FETCH_TIMEOUT_SECONDS", 10.0),
            pipeline_deadline_seconds=_float_env("PIPELINE_DEADLINE_SECONDS", 120.0),
            max_content_tokens=_int_env("MAX_CONTENT_TOKENS", 5_000),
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
    @property
    def active_provider(self) -> str:
        """Which LLM provider will be used, or ``""`` if none is available."""
        if self.llm_provider == "gemini" and self.gemini_api_key:
            return "gemini"
        if self.llm_provider == "groq" and self.groq_api_key:
            return "groq"
        if not self.llm_provider:
            # Groq first when both keys are present: verified fast and available
            # on 2026-12-02, while the Gemini free endpoint was returning 503
            # "high demand". Set LLM_PROVIDER to override.
            if self.groq_api_key:
                return "groq"
            if self.gemini_api_key:
                return "gemini"
        return ""

    @property
    def active_model(self) -> str:
        """Model ID that will be used, or ``""`` if no provider is available."""
        return {"gemini": self.gemini_model, "groq": self.groq_model}.get(
            self.active_provider, ""
        )

    def missing_keys(self) -> list[str]:
        """Names of the keys that must be supplied before a run can happen."""
        missing: list[str] = []
        if not self.tavily_api_key:
            missing.append("TAVILY_API_KEY")
        if not self.active_provider:
            if self.llm_provider == "gemini":
                missing.append("GEMINI_API_KEY")
            elif self.llm_provider == "groq":
                missing.append("GROQ_API_KEY")
            else:
                missing.append("GEMINI_API_KEY or GROQ_API_KEY")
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
            "tavily_api_key_present": bool(self.tavily_api_key),
            "gemini_api_key_present": bool(self.gemini_api_key),
            "groq_api_key_present": bool(self.groq_api_key),
            "max_results_per_query": self.max_results_per_query,
            "max_sources_total": self.max_sources_total,
            "fetch_concurrency": self.fetch_concurrency,
            "fetch_timeout_seconds": self.fetch_timeout_seconds,
            "pipeline_deadline_seconds": self.pipeline_deadline_seconds,
            "max_content_tokens": self.max_content_tokens,
            "log_dir": str(self.log_dir),
        }

    @property
    def runs_dir(self) -> Path:
        return self.log_dir / "runs"


def is_secret_env_name(name: str) -> bool:
    """True if an environment variable name looks like a credential."""
    upper = name.upper()
    return any(upper.endswith(suffix) for suffix in _SECRET_SUFFIXES)
