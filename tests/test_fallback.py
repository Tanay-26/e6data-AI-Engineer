"""Provider fallback. MOCKED — fake clients only, no network.

The contract: fall back for temporary failures (rate limits, quota exhaustion,
upstream 5xx), never for a bad key, an oversized request or a bug. Each
provider is tried at most once per call, so no loop is possible.
"""

from __future__ import annotations

import pytest

from src.config import Config
from src.errors import (
    AllProvidersFailed,
    ContextTooLargeError,
    LLMAuthError,
    LLMError,
    RateLimitError,
)
from src.llm import build_llm_client, build_provider_client
from src.llm.base import LLMClient, LLMResponse
from src.llm.fallback import FallbackLLMClient, is_temporary


class StubClient(LLMClient):
    """Succeeds, or raises a scripted error. Counts its calls."""

    def __init__(self, provider: str, *, error: Exception | None = None,
                 text: str = "ok") -> None:
        super().__init__(f"{provider}-model")
        self.provider = provider
        self.error = error
        self.text = text
        self.calls = 0

    async def complete(self, **kwargs) -> LLMResponse:
        self.calls += 1
        if self.error is not None:
            raise self.error
        return LLMResponse(text=self.text, provider=self.provider, model=self.model,
                           latency_ms=1.0, prompt_tokens=10, completion_tokens=5,
                           total_tokens=15)


async def _run(chain, **kw):
    client = FallbackLLMClient(chain, **kw)
    return client, await client.complete(system="s", user="u")


# ------------------------------------------------------- when to fall back
@pytest.mark.parametrize("error", [
    RateLimitError("429 rate limit"),
    RateLimitError("tokens per day (TPD): Limit 200000, Used 199999"),
    LLMError("upstream error 503 on model"),
    LLMError("Groq call failed: Connection error."),
])
async def test_temporary_failures_fall_back(error):
    primary = StubClient("groq", error=error)
    secondary = StubClient("openrouter")
    client, response = await _run([primary, secondary])
    assert response.provider == "openrouter"
    assert primary.calls == 1 and secondary.calls == 1
    assert response.raw_meta["fallback_used"] is True
    assert response.raw_meta["fallback_from"] == ["groq"]
    assert client.active is secondary


@pytest.mark.parametrize("error", [
    LLMAuthError("401 invalid api key"),
    ContextTooLargeError("413 request too large"),
    ValueError("a programming error"),
])
async def test_permanent_failures_do_not_fall_back(error):
    """A bad key must fail loudly, not hide behind another provider."""
    primary = StubClient("groq", error=error)
    secondary = StubClient("openrouter")
    with pytest.raises(type(error)):
        await _run([primary, secondary])
    assert secondary.calls == 0, "the second provider must never have been tried"


def test_classification_table():
    assert is_temporary(RateLimitError("429"))
    assert is_temporary(LLMError("503 high demand"))
    assert not is_temporary(LLMAuthError("bad key"))
    assert not is_temporary(ContextTooLargeError("too big"))
    assert not is_temporary(KeyError("bug"))
    assert not is_temporary(LLMError("the model wrote nonsense"))


# ------------------------------------------------------------- the mechanics
async def test_first_provider_is_used_when_it_works():
    primary = StubClient("groq")
    secondary = StubClient("openrouter")
    _, response = await _run([primary, secondary])
    assert response.provider == "groq"
    assert secondary.calls == 0
    assert "fallback_used" not in (response.raw_meta or {})


async def test_each_provider_is_tried_at_most_once():
    """No loop: three providers, three calls, then it gives up."""
    chain = [StubClient(name, error=RateLimitError("429")) for name in
             ("groq", "openrouter", "gemini")]
    with pytest.raises(AllProvidersFailed) as exc:
        await _run(chain)
    assert [c.calls for c in chain] == [1, 1, 1]
    for name in ("groq", "openrouter", "gemini"):
        assert name in str(exc.value)


async def test_it_falls_through_several_providers_to_a_working_one():
    chain = [
        StubClient("groq", error=RateLimitError("429")),
        StubClient("openrouter", error=LLMError("503 unavailable")),
        StubClient("gemini"),
    ]
    _, response = await _run(chain)
    assert response.provider == "gemini"
    assert response.raw_meta["fallback_from"] == ["groq", "openrouter"]


async def test_a_single_provider_chain_just_raises():
    with pytest.raises(RateLimitError):
        await _run([StubClient("groq", error=RateLimitError("429"))])


def test_an_empty_chain_is_rejected():
    with pytest.raises(ValueError):
        FallbackLLMClient([])


# ------------------------------------------------------------------ logging
async def test_every_switch_is_reported_to_the_callback():
    recorded: list[dict] = []
    chain = [StubClient("groq", error=RateLimitError("429 slow down")),
             StubClient("openrouter")]
    await _run(chain, on_fallback=recorded.append)

    assert len(recorded) == 1
    event = recorded[0]
    assert event["from_provider"] == "groq"
    assert event["to_provider"] == "openrouter"
    assert event["from_model"] == "groq-model"
    assert event["to_model"] == "openrouter-model"
    assert event["reason"] == "RateLimitError"
    assert "429" in event["error"]


async def test_the_callback_never_sees_a_secret():
    """Error text is logged, so it must survive redaction without leaking."""
    from src.logging_system.logger import REDACTED, redact

    recorded: list[dict] = []
    chain = [StubClient("groq", error=RateLimitError(
        "401 for key gsk_abcdefghijklmnopqrstuvwxyz12")), StubClient("openrouter")]
    # RateLimitError so that it does fall back and the callback fires.
    await _run(chain, on_fallback=recorded.append)
    cleaned = redact(recorded[0])
    assert "gsk_abcdefghijklmnopqrstuvwxyz12" not in str(cleaned)
    assert REDACTED in cleaned["error"]


# ------------------------------------------------------------ the factory
def test_factory_builds_a_chain_when_several_keys_exist():
    config = Config(tavily_api_key="t", groq_api_key="g", openrouter_api_key="o",
                    llm_provider="groq")
    assert config.fallback_providers == ["openrouter"]


def test_factory_respects_the_chosen_primary():
    config = Config(tavily_api_key="t", groq_api_key="g", openrouter_api_key="o",
                    llm_provider="openrouter")
    assert config.active_provider == "openrouter"
    assert config.fallback_providers == ["groq"]


def test_fallback_can_be_switched_off():
    config = Config(tavily_api_key="t", groq_api_key="g", openrouter_api_key="o",
                    enable_provider_fallback=False)
    assert config.fallback_providers == []


def test_a_single_configured_provider_is_not_wrapped(monkeypatch):
    built: list[str] = []

    def fake_build(_config, provider):
        built.append(provider)
        return StubClient(provider)

    monkeypatch.setattr("src.llm.build_provider_client", fake_build)
    config = Config(tavily_api_key="t", openrouter_api_key="o")
    client = build_llm_client(config)
    assert not isinstance(client, FallbackLLMClient)
    assert built == ["openrouter"]


def test_chain_order_follows_provider_order(monkeypatch):
    monkeypatch.setattr("src.llm.build_provider_client",
                        lambda _c, p: StubClient(p))
    config = Config(tavily_api_key="t", groq_api_key="g", openrouter_api_key="o",
                    gemini_api_key="x")
    client = build_llm_client(config)
    assert isinstance(client, FallbackLLMClient)
    assert client.provider_names == ["groq", "openrouter", "gemini"]


# -------------------------------------------- through the whole agent
PLAN_JSON = (
    '{"interpretation":"compare storage layouts",'
    '"information_needed":["how each stores data"],'
    '"search_queries":["columnar vs row storage engines"],'
    '"source_types":["docs"],"how_results_will_be_used":"compare"}'
)
ANSWER = "## Research question\n...\n## Key findings\n- Columnar scans less [1].\n"
PAGE = (
    "<html><body><article><p>"
    + "Columnar storage engines keep each column together while row based engines "
    "store whole records, which changes how much data a query must scan. " * 8
    + "</p></article></body></html>"
)


class ScriptedClient(StubClient):
    """Answers planning and synthesis properly, or fails as scripted."""

    async def complete(self, **kwargs) -> LLMResponse:
        self.calls += 1
        if self.error is not None:
            raise self.error
        text = PLAN_JSON if kwargs.get("json_mode") else ANSWER
        return LLMResponse(text=text, provider=self.provider, model=self.model,
                           latency_ms=1.0, prompt_tokens=100, completion_tokens=50,
                           total_tokens=150)


async def test_agent_falls_back_and_records_it_in_the_run_log(tmp_path, monkeypatch):
    """A rate-limited primary must not fail the run, and must be visible."""
    import httpx
    import respx

    from src.agent import ResearchAgent
    from src.logging_system import events as E
    from src.logging_system.reporter import read_jsonl
    from tests.conftest import FakeSearchBackend, make_result

    chain = [
        ScriptedClient("groq", error=RateLimitError("429 tokens per day exhausted")),
        ScriptedClient("openrouter"),
    ]
    monkeypatch.setattr("src.agent.build_llm_client",
                        lambda _c, **kw: FallbackLLMClient(chain, **kw))

    config = Config(tavily_api_key="t", groq_api_key="g", openrouter_api_key="o",
                    llm_provider="groq", log_dir=tmp_path / "logs",
                    pipeline_deadline_seconds=30.0)
    backend = FakeSearchBackend(
        {"columnar vs row storage engines": [
            make_result("https://example.com/a", "columnar row storage engines", "snippet")]}
    )
    agent = ResearchAgent(config, search_backend=backend)

    with respx.mock as mock:
        mock.get("https://example.com/a").mock(return_value=httpx.Response(200, html=PAGE))
        result = await agent.run("What are the differences between columnar and row storage?")

    assert result.status == "completed", result.error
    assert result.provider_used == "openrouter"
    assert result.fallback_from == ["groq"]

    records = read_jsonl(result.log_path)
    switches = [r for r in records if r["event"] == E.PROVIDER_FALLBACK]
    assert switches, "the provider switch must appear in the log"
    assert switches[0]["from_provider"] == "groq"
    assert switches[0]["to_provider"] == "openrouter"
    assert switches[0]["status"] == E.STATUS_WARNING

    completed = [r for r in records if r["event"] == E.RUN_COMPLETED][0]
    assert completed["provider_used"] == "openrouter"
    assert completed["fallback_from"] == ["groq"]


async def test_agent_does_not_fall_back_on_a_bad_key(tmp_path, monkeypatch):
    import httpx
    import respx

    from src.agent import ResearchAgent
    from src.logging_system import events as E
    from src.logging_system.reporter import read_jsonl
    from tests.conftest import FakeSearchBackend, make_result

    chain = [ScriptedClient("groq", error=LLMAuthError("401 invalid api key")),
             ScriptedClient("openrouter")]
    monkeypatch.setattr("src.agent.build_llm_client",
                        lambda _c, **kw: FallbackLLMClient(chain, **kw))

    config = Config(tavily_api_key="t", groq_api_key="g", openrouter_api_key="o",
                    llm_provider="groq", log_dir=tmp_path / "logs",
                    pipeline_deadline_seconds=30.0)
    backend = FakeSearchBackend(
        {"columnar vs row storage engines": [
            make_result("https://example.com/a", "columnar row storage engines", "snippet")]}
    )
    agent = ResearchAgent(config, search_backend=backend)
    with respx.mock as mock:
        mock.get("https://example.com/a").mock(return_value=httpx.Response(200, html=PAGE))
        result = await agent.run("What are the differences between columnar and row storage?")

    # Planning degrades to heuristics, synthesis fails: the key problem surfaces.
    assert result.status == "failed"
    assert chain[1].calls == 0, "a bad key must never fall back to another provider"
    assert not [r for r in read_jsonl(result.log_path)
                if r["event"] == E.PROVIDER_FALLBACK]
