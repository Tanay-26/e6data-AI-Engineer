"""OpenRouter adapter. MOCKED — the SDK call is patched, no network, no credits.

Covers the cases that actually differ between providers: how errors are
classified (a bad key must never look like a rate limit), how usage is read,
and OpenRouter's habit of reporting upstream failures inside a 200 body.
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from src.config import Config
from src.errors import ContextTooLargeError, LLMAuthError, LLMError, RateLimitError
from src.llm.openrouter import DEFAULT_BASE_URL, OpenRouterClient


def _response(content="an answer", *, prompt=120, completion=45, total=165,
              model="google/gemma-4-31b-it:free", finish="stop", error=None):
    message = SimpleNamespace(content=content)
    choice = SimpleNamespace(message=message, finish_reason=finish)
    usage = SimpleNamespace(prompt_tokens=prompt, completion_tokens=completion,
                            total_tokens=total)
    return SimpleNamespace(choices=[choice], usage=usage, model=model,
                           id="gen-123", error=error)


def _client(model="google/gemma-4-31b-it:free") -> OpenRouterClient:
    return OpenRouterClient("test-key-not-real", model)


def _patch(result=None, *, side_effect=None):
    return patch(
        "openai.resources.chat.completions.AsyncCompletions.create",
        new=AsyncMock(return_value=result, side_effect=side_effect),
    )


class _Status(Exception):
    """Stands in for an SDK error carrying an HTTP status."""

    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status_code = status


# ------------------------------------------------------------------ success
async def test_successful_response_is_parsed():
    with _patch(_response()):
        result = await _client().complete(system="s", user="u")
    assert result.text == "an answer"
    assert result.provider == "openrouter"
    assert result.model == "google/gemma-4-31b-it:free"
    assert result.latency_ms > 0


async def test_token_usage_is_extracted():
    with _patch(_response(prompt=321, completion=123, total=444)):
        result = await _client().complete(system="s", user="u")
    assert (result.prompt_tokens, result.completion_tokens) == (321, 123)
    assert result.total_tokens == 444


async def test_total_tokens_are_derived_when_absent():
    response = _response(prompt=10, completion=5, total=None)
    response.usage.total_tokens = None
    with _patch(response):
        result = await _client().complete(system="s", user="u")
    assert result.total_tokens == 15


async def test_missing_usage_is_reported_as_unavailable_not_invented():
    response = _response()
    response.usage = None
    with _patch(response):
        result = await _client().complete(system="s", user="u")
    assert result.prompt_tokens is None
    assert result.usage_dict()["usage"] == "unavailable"


async def test_cost_is_unavailable_without_a_verified_price():
    with _patch(_response()):
        result = await _client().complete(system="s", user="u")
    assert result.estimated_cost_usd is None
    assert "no verified published price" in result.usage_note


async def test_served_by_model_is_recorded():
    """A ':free' alias may be routed to a different upstream model."""
    with _patch(_response(model="google/gemma-4-31b-it")):
        result = await _client().complete(system="s", user="u")
    assert result.raw_meta["served_by"] == "google/gemma-4-31b-it"


async def test_json_mode_sets_response_format():
    mock = AsyncMock(return_value=_response('{"a":1}'))
    with patch("openai.resources.chat.completions.AsyncCompletions.create", new=mock):
        await _client().complete(system="s", user="u", json_mode=True)
    assert mock.await_args.kwargs["response_format"] == {"type": "json_object"}


async def test_system_and_user_messages_are_sent_separately():
    mock = AsyncMock(return_value=_response())
    with patch("openai.resources.chat.completions.AsyncCompletions.create", new=mock):
        await _client().complete(system="SYSTEM RULES", user="the question")
    messages = mock.await_args.kwargs["messages"]
    assert messages[0] == {"role": "system", "content": "SYSTEM RULES"}
    assert messages[1] == {"role": "user", "content": "the question"}


# ------------------------------------------------------------ error mapping
@pytest.mark.parametrize("status", [401, 403])
async def test_invalid_api_key_is_an_auth_error_not_a_rate_limit(status):
    """A bad key must never be mistaken for something temporary."""
    with _patch(side_effect=_Status(status, "No auth credentials found")):
        with pytest.raises(LLMAuthError) as exc:
            await _client().complete(system="s", user="u")
    assert not isinstance(exc.value, RateLimitError)
    assert "API key" in exc.value.user_message


async def test_insufficient_credits_is_permanent_and_explains_the_fix():
    with _patch(side_effect=_Status(402, "Insufficient credits")):
        with pytest.raises(LLMAuthError) as exc:
            await _client().complete(system="s", user="u")
    assert ":free" in exc.value.user_message


async def test_rate_limit_is_classified_as_such():
    with _patch(side_effect=_Status(429, "Rate limit exceeded")):
        with pytest.raises(RateLimitError):
            await _client().complete(system="s", user="u")


async def test_quota_wording_is_also_a_rate_limit():
    with _patch(side_effect=_Status(429, "Daily quota exceeded for free models")):
        with pytest.raises(RateLimitError):
            await _client().complete(system="s", user="u")


@pytest.mark.parametrize("status", [500, 502, 503])
async def test_server_errors_are_plain_llm_errors(status):
    with _patch(side_effect=_Status(status, "upstream exploded")):
        with pytest.raises(LLMError) as exc:
            await _client().complete(system="s", user="u")
    assert not isinstance(exc.value, (RateLimitError, LLMAuthError))
    assert str(status) in str(exc.value)


async def test_oversized_context_is_classified_for_shrinking():
    with _patch(side_effect=_Status(400, "maximum context length is 8192 tokens")):
        with pytest.raises(ContextTooLargeError):
            await _client().complete(system="s", user="u")


# --------------------------------------------------------- malformed output
async def test_no_choices_is_an_error_not_a_crash():
    response = _response()
    response.choices = []
    with _patch(response):
        with pytest.raises(LLMError) as exc:
            await _client().complete(system="s", user="u")
    assert "no choices" in str(exc.value)


async def test_empty_content_explains_the_likely_cause():
    with _patch(_response(content="", finish="length")):
        with pytest.raises(LLMError) as exc:
            await _client().complete(system="s", user="u", max_output_tokens=16)
    assert "finish_reason=length" in str(exc.value)


async def test_upstream_error_inside_a_200_body_is_classified():
    """OpenRouter reports some upstream failures in the response payload."""
    with _patch(_response(error={"code": 429, "message": "upstream rate limited"})):
        with pytest.raises(RateLimitError):
            await _client().complete(system="s", user="u")


async def test_upstream_auth_error_inside_a_200_body_stays_permanent():
    with _patch(_response(error={"code": 401, "message": "invalid api key"})):
        with pytest.raises(LLMAuthError):
            await _client().complete(system="s", user="u")


# ------------------------------------------------------------ configuration
def test_default_base_url_is_openrouter():
    assert DEFAULT_BASE_URL == "https://openrouter.ai/api/v1"
    assert _client().base_url == DEFAULT_BASE_URL


def test_base_url_is_configurable():
    client = OpenRouterClient("k", "m", "https://proxy.internal/v1")
    assert client.base_url == "https://proxy.internal/v1"


def test_missing_openrouter_key_is_reported_with_where_to_get_one():
    from src.config import KEY_SOURCES
    from src.errors import ConfigError
    from src.llm import build_provider_client

    config = Config(tavily_api_key="t")
    with pytest.raises(ConfigError) as exc:
        build_provider_client(config, "openrouter")
    assert "OPENROUTER_API_KEY" in exc.value.user_message
    assert "openrouter.ai" in KEY_SOURCES["OPENROUTER_API_KEY"]


def test_openrouter_is_selectable_through_llm_provider():
    config = Config(tavily_api_key="t", openrouter_api_key="k", llm_provider="openrouter")
    assert config.active_provider == "openrouter"
    assert config.active_model == "nvidia/nemotron-3.5-super-vl:free"
    assert config.is_runnable


def test_selecting_openrouter_without_its_key_is_not_runnable():
    config = Config(tavily_api_key="t", groq_api_key="g", llm_provider="openrouter")
    assert config.active_provider == ""
    assert config.missing_keys() == ["OPENROUTER_API_KEY"]
