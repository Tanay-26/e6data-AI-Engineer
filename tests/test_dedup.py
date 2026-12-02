"""URL and title deduplication. MOCKED — pure functions."""

from __future__ import annotations

import pytest

from src.logging_system import events as E
from src.search import Deduplicator, search_all
from src.utils import normalize_url, titles_are_near_duplicates
from tests.conftest import FakeSearchBackend, make_result


@pytest.mark.parametrize(
    "a,b",
    [
        ("https://example.com/page", "https://example.com/page/"),
        ("https://example.com/page", "https://www.example.com/page"),
        ("https://example.com/page", "http://example.com/page"),
        ("https://example.com/page", "https://example.com/page#section"),
        ("https://example.com/p?a=1&b=2", "https://example.com/p?b=2&a=1"),
        ("https://example.com/p?x=1", "https://example.com/p?x=1&utm_source=news"),
    ],
)
def test_urls_that_mean_the_same_page_normalise_identically(a, b):
    assert normalize_url(a) == normalize_url(b)


def test_genuinely_different_urls_stay_different():
    assert normalize_url("https://example.com/a") != normalize_url("https://example.com/b")
    assert normalize_url("https://example.com/p?id=1") != normalize_url("https://example.com/p?id=2")


def test_deduplicator_flags_repeat_url_and_near_title():
    dedup = Deduplicator()
    first = make_result("https://example.com/kafka", "Kafka vs RabbitMQ: a comparison")
    assert dedup.check(first) is None
    dedup.add(first)
    assert "URL" in dedup.check(make_result("https://www.example.com/kafka/", "Other title"))
    assert "title" in dedup.check(
        make_result("https://mirror.org/kafka", "Kafka vs RabbitMQ: A Comparison")
    )
    assert dedup.check(make_result("https://other.com/x", "Something entirely different")) is None


def test_near_duplicate_titles_threshold():
    assert titles_are_near_duplicates("Kafka vs RabbitMQ", "kafka vs rabbitmq")
    assert not titles_are_near_duplicates("Kafka vs RabbitMQ", "A history of Portuguese tiles")
    assert not titles_are_near_duplicates("", "anything")


async def test_duplicates_across_queries_are_logged_once_and_dropped(logger, tavily_payload):
    from src.search import parse_tavily_payload

    results = parse_tavily_payload(tavily_payload, "q1")
    backend = FakeSearchBackend({"q1": results, "q2": results})
    merged = await search_all(
        ["q1", "q2"], backend, logger, max_results_per_query=5, max_sources_total=8
    )
    urls = [r.url for r in merged]
    assert len(urls) == len(set(urls))
    # The mirrored article (same title, different host) is caught too.
    assert len(merged) == 2
    assert logger.events_of(E.DUPLICATE_DETECTED)
