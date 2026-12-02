"""Configuration loading and validation. MOCKED — no network, no real keys."""

from __future__ import annotations

import pytest

from src.config import Config, is_secret_env_name
from src.errors import ConfigError


def test_missing_keys_are_reported_not_crashed(monkeypatch):
    cfg = Config.load(env_file=None)
    assert not cfg.is_runnable
    assert "TAVILY_API_KEY" in cfg.missing_keys()
    assert "GROQ_API_KEY, OPENROUTER_API_KEY or GEMINI_API_KEY" in cfg.missing_keys()


def test_require_runnable_names_the_missing_key_and_where_to_get_it():
    with pytest.raises(ConfigError) as exc:
        Config().require_runnable()
    assert "TAVILY_API_KEY" in exc.value.user_message
    assert "https://" in exc.value.user_message


def test_provider_defaults_to_whichever_key_is_present():
    assert Config(groq_api_key="g").active_provider == "groq"
    assert Config(gemini_api_key="g").active_provider == "gemini"
    # Explicit preference wins when both are present.
    both = Config(gemini_api_key="a", groq_api_key="b", llm_provider="groq")
    assert both.active_provider == "groq"
    assert both.active_model == both.groq_model


def test_explicit_provider_without_its_key_is_not_runnable():
    cfg = Config(tavily_api_key="t", groq_api_key="g", llm_provider="gemini")
    assert cfg.active_provider == ""
    assert cfg.missing_keys() == ["GEMINI_API_KEY"]


def test_invalid_provider_rejected(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "mistral")
    with pytest.raises(ConfigError):
        Config.load(env_file=None)


def test_non_numeric_setting_rejected_at_startup(monkeypatch):
    monkeypatch.setenv("MAX_SOURCES_TOTAL", "lots")
    with pytest.raises(ConfigError):
        Config.load(env_file=None)


@pytest.mark.parametrize(
    "field,value",
    [("max_sources_total", 0), ("fetch_concurrency", 999), ("max_content_tokens", 1)],
)
def test_out_of_range_settings_rejected(field, value):
    with pytest.raises(ConfigError):
        Config(**{field: value}).validate_bounds()


def test_deadline_must_exceed_per_page_timeout():
    with pytest.raises(ConfigError):
        Config(fetch_timeout_seconds=30, pipeline_deadline_seconds=10).validate_bounds()


def test_describe_contains_no_secret_values():
    cfg = Config(tavily_api_key="tvly-REALSECRET", gemini_api_key="AIzaREALSECRET")
    described = repr(cfg.describe())
    assert "REALSECRET" not in described
    assert cfg.describe()["tavily_api_key_present"] is True


def test_is_secret_env_name():
    assert is_secret_env_name("TAVILY_API_KEY")
    assert is_secret_env_name("some_token")
    assert not is_secret_env_name("MAX_SOURCES_TOTAL")
