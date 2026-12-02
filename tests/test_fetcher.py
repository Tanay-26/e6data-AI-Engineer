"""Page retrieval and extraction. MOCKED via respx — no real HTTP."""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest
import respx

from src.fetcher import MIN_USEFUL_CHARS, extract_main_text, fetch_all
from src.logging_system import events as E
from tests.conftest import make_result

FIXTURES = Path(__file__).parent / "fixtures"
GOOD_HTML = (FIXTURES / "simple_page.html").read_text()


def _client(timeout: float = 5.0) -> httpx.AsyncClient:
    return httpx.AsyncClient(follow_redirects=True, timeout=timeout)


def test_extraction_pulls_article_text_out_of_html():
    text = extract_main_text(GOOD_HTML, "https://example.com/a")
    assert "Columnar storage engines" in text
    assert "<p>" not in text


async def test_successful_fetch_is_logged_with_length_not_raw_html(logger):
    with respx.mock(assert_all_called=True) as mock:
        mock.get("https://example.com/a").mock(
            return_value=httpx.Response(200, html=GOOD_HTML)
        )
        async with _client() as client:
            results = await fetch_all(
                [make_result("https://example.com/a", "Columnar storage")],
                logger, concurrency=2, timeout=5.0, client=client,
            )
    assert results[0].status == "fetched"
    assert "Columnar storage engines" in results[0].content
    event = logger.events_of(E.PAGE_RETRIEVED)[0]
    assert event["content_length"] > MIN_USEFUL_CHARS
    assert "<html" not in str(event)           # raw HTML is never logged
    assert len(event["content_excerpt"]) <= 560


@pytest.mark.parametrize("status", [403, 404, 500])
async def test_http_errors_degrade_to_the_snippet_instead_of_failing(logger, status):
    with respx.mock as mock:
        mock.get("https://example.com/x").mock(return_value=httpx.Response(status))
        async with _client() as client:
            results = await fetch_all(
                [make_result("https://example.com/x", "T", "a useful snippet")],
                logger, concurrency=2, timeout=5.0, client=client,
            )
    assert results[0].status == "snippet_fallback"
    assert results[0].content == "a useful snippet"
    assert logger.events_of(E.PAGE_RETRIEVAL_FAILED)


async def test_404_is_not_retried(logger):
    with respx.mock as mock:
        route = mock.get("https://example.com/gone").mock(
            return_value=httpx.Response(404)
        )
        async with _client() as client:
            await fetch_all(
                [make_result("https://example.com/gone")],
                logger, concurrency=2, timeout=5.0, client=client,
            )
    assert route.call_count == 1


async def test_timeout_degrades_and_is_logged(logger):
    with respx.mock as mock:
        mock.get("https://slow.example.com/").mock(side_effect=httpx.ConnectTimeout("too slow"))
        async with _client(timeout=0.1) as client:
            results = await fetch_all(
                [make_result("https://slow.example.com/", "Slow", "snippet")],
                logger, concurrency=2, timeout=0.1, client=client,
            )
    assert results[0].status == "snippet_fallback"
    assert logger.events_of(E.PAGE_RETRIEVAL_FAILED)


async def test_non_html_content_type_is_skipped(logger):
    with respx.mock as mock:
        mock.get("https://example.com/report.pdf").mock(
            return_value=httpx.Response(200, content=b"%PDF-1.7 binary",
                                        headers={"content-type": "application/pdf"})
        )
        async with _client() as client:
            results = await fetch_all(
                [make_result("https://example.com/report.pdf", "A PDF", "snippet")],
                logger, concurrency=2, timeout=5.0, client=client,
            )
    assert results[0].status == "snippet_fallback"
    assert "content type" in results[0].error


async def test_empty_extraction_degrades(logger):
    with respx.mock as mock:
        mock.get("https://empty.example.com/").mock(
            return_value=httpx.Response(200, html="<html><body><div></div></body></html>")
        )
        async with _client() as client:
            results = await fetch_all(
                [make_result("https://empty.example.com/", "Empty", "snippet")],
                logger, concurrency=2, timeout=5.0, client=client,
            )
    assert results[0].status == "snippet_fallback"
    assert "extraction produced" in results[0].error


async def test_fetches_are_bounded_by_the_semaphore(logger):
    """More URLs than the concurrency limit must never be in flight at once."""
    import asyncio

    in_flight = 0
    peak = 0

    async def handler(request):
        nonlocal in_flight, peak
        in_flight += 1
        peak = max(peak, in_flight)
        await asyncio.sleep(0.01)
        in_flight -= 1
        return httpx.Response(200, html=GOOD_HTML)

    with respx.mock as mock:
        mock.get(host="many.example.com").mock(side_effect=handler)
        async with _client() as client:
            await fetch_all(
                [make_result(f"https://many.example.com/{i}") for i in range(12)],
                logger, concurrency=3, timeout=5.0, client=client,
            )
    assert peak <= 3


async def test_one_broken_page_does_not_stop_the_others(logger):
    with respx.mock as mock:
        mock.get("https://good.example.com/").mock(return_value=httpx.Response(200, html=GOOD_HTML))
        mock.get("https://bad.example.com/").mock(side_effect=httpx.ConnectError("refused"))
        async with _client() as client:
            results = await fetch_all(
                [make_result("https://good.example.com/"), make_result("https://bad.example.com/")],
                logger, concurrency=2, timeout=5.0, client=client,
            )
    statuses = sorted(r.status for r in results)
    assert statuses == ["fetched", "snippet_fallback"]
