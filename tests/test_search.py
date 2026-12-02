"""Search integration. MOCKED — fixture payloads and a fake backend, no network."""

from __future__ import annotations

import pytest

from src.errors import NoResultsError, RateLimitError, SearchError
from src.logging_system import events as E
from src.search import parse_tavily_payload, search_all
from tests.conftest import FakeSearchBackend, make_result


def test_parses_a_real_shaped_tavily_payload(tavily_payload):
    results = parse_tavily_payload(tavily_payload, "kafka vs rabbitmq")
    # The entry with an empty URL is dropped, not crashed on.
    assert len(results) == 3
    assert results[0].score == 0.94
    assert results[0].published_date == "2026-03-11"
    assert results[0].query == "kafka vs rabbitmq"


def test_malformed_payload_returns_nothing_instead_of_raising():
    assert parse_tavily_payload({}, "q") == []
    assert parse_tavily_payload({"results": None}, "q") == []


async def test_concurrent_queries_all_run_and_merge(logger):
    backend = FakeSearchBackend(
        {
            "q1": [make_result("https://a.com/1", "One")],
            "q2": [make_result("https://b.com/2", "Two")],
            "q3": [make_result("https://c.com/3", "Three")],
        }
    )
    merged = await search_all(
        ["q1", "q2", "q3"], backend, logger,
        max_results_per_query=5, max_sources_total=8,
    )
    assert len(merged) == 3
    assert set(backend.queries) == {"q1", "q2", "q3"}
    assert len(logger.events_of(E.SEARCH_COMPLETED)) == 3


async def test_zero_results_raises_a_friendly_no_results_error(logger):
    backend = FakeSearchBackend({"q1": []})
    with pytest.raises(NoResultsError) as exc:
        await search_all(["q1"], backend, logger, max_results_per_query=5, max_sources_total=8)
    assert "No web sources were found" in exc.value.user_message


async def test_one_failing_query_does_not_kill_the_run(logger):
    class PartlyBroken(FakeSearchBackend):
        async def search(self, query, max_results):
            if query == "bad":
                raise SearchError("provider exploded")
            return [make_result("https://ok.com/x", "Fine")]

    merged = await PartlyBroken().search("good", 5)  # sanity
    assert merged

    backend = PartlyBroken()
    results = await search_all(
        ["bad", "good"], backend, logger, max_results_per_query=5, max_sources_total=8
    )
    assert len(results) == 1
    failures = logger.events_of(E.SEARCH_FAILED)
    assert any(e["status"] == E.STATUS_FAILED for e in failures)


async def test_search_retries_then_succeeds_and_logs_rate_limit(logger, monkeypatch):
    monkeypatch.setattr("src.search.retry_async", _instant_retry())

    class Flaky(FakeSearchBackend):
        calls = 0

        async def search(self, query, max_results):
            Flaky.calls += 1
            if Flaky.calls == 1:
                raise RateLimitError("429 slow down", retry_after=0.0)
            return [make_result("https://ok.com/x", "Fine")]

    results = await search_all(
        ["q"], Flaky(), logger, max_results_per_query=5, max_sources_total=8
    )
    assert len(results) == 1
    assert logger.events_of(E.RATE_LIMIT_HIT)


async def test_source_cap_is_enforced_and_logged(logger):
    backend = FakeSearchBackend(
        {"q": [make_result(f"https://s{i}.com/p", f"Title {i}") for i in range(10)]}
    )
    results = await search_all(
        ["q"], backend, logger, max_results_per_query=10, max_sources_total=3
    )
    assert len(results) == 3
    rejected = logger.events_of(E.SOURCE_REJECTED)
    assert len(rejected) == 7
    assert "MAX_SOURCES_TOTAL" in rejected[0]["reason"]


def _instant_retry():
    """Wrap retry_async so backoff sleeps are instant in tests."""
    from src.utils import retry_async

    async def no_sleep(_seconds: float) -> None:
        return None

    async def wrapper(func, **kwargs):
        kwargs["sleep"] = no_sleep
        return await retry_async(func, **kwargs)

    return wrapper


async def test_bad_api_key_is_reported_as_an_auth_error_not_as_no_results(logger):
    """An invalid key must not tell the user to rephrase their question.

    Regression guard for run_20261202_073855_6368d719, where a deliberately
    invalid TAVILY_API_KEY surfaced as "No web sources were found for that
    question" and the real 401 was visible only in the log.
    """
    from src.errors import ProviderAuthError

    backend = FakeSearchBackend(error=ProviderAuthError("401 unauthorized"))
    with pytest.raises(ProviderAuthError) as exc:
        await search_all(["q"], backend, logger, max_results_per_query=5, max_sources_total=8)
    assert "API key" in exc.value.user_message
    assert "rephrase" not in exc.value.user_message.lower()


async def test_all_queries_failing_reports_the_provider_error(logger):
    backend = FakeSearchBackend(error=SearchError("provider exploded"))
    with pytest.raises(SearchError) as exc:
        await search_all(["q1", "q2"], backend, logger,
                         max_results_per_query=5, max_sources_total=8)
    assert not isinstance(exc.value, NoResultsError)
    assert "provider exploded" in exc.value.user_message


async def test_genuinely_empty_results_still_say_no_sources_found(logger):
    backend = FakeSearchBackend({"q": []})
    with pytest.raises(NoResultsError) as exc:
        await search_all(["q"], backend, logger, max_results_per_query=5, max_sources_total=8)
    assert "No web sources were found" in exc.value.user_message
