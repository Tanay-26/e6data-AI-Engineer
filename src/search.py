"""Web search via Tavily, with concurrent queries and deduplication.

Queries are independent, so they run concurrently. Results are merged through
one deduplicator that collapses the same page reached by different queries —
by normalised URL first, then by near-identical title (the same wire story
republished under different URLs).
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Any, Protocol

from .errors import NoResultsError, ProviderAuthError, RateLimitError, SearchError
from .logging_system import events as E
from .logging_system.logger import ExecutionLogger, excerpt
from .utils import normalize_url, retry_async, timer, titles_are_near_duplicates


@dataclass(slots=True)
class SearchResult:
    """One candidate source, before its page has been fetched."""

    url: str
    title: str
    snippet: str
    score: float | None = None
    published_date: str | None = None
    query: str = ""
    normalized_url: str = field(default="", repr=False)

    def __post_init__(self) -> None:
        if not self.normalized_url:
            self.normalized_url = normalize_url(self.url)

    def as_log_dict(self) -> dict[str, Any]:
        return {
            "url": self.url,
            "title": self.title,
            "snippet": excerpt(self.snippet, 200),
            "provider_score": self.score,
            "published_date": self.published_date,
            "from_query": self.query,
        }


class SearchBackend(Protocol):
    """What ``search_all`` needs from a search provider."""

    name: str

    async def search(self, query: str, max_results: int) -> list[SearchResult]:
        ...


class TavilyBackend:
    """Tavily search. Real HTTP; no mocking in this path."""

    name = "tavily"

    def __init__(self, api_key: str, *, search_depth: str = "basic") -> None:
        from tavily import AsyncTavilyClient

        self._client = AsyncTavilyClient(api_key=api_key)
        self._search_depth = search_depth

    async def search(self, query: str, max_results: int) -> list[SearchResult]:
        try:
            payload = await self._client.search(
                query=query,
                max_results=max_results,
                search_depth=self._search_depth,
                include_answer=False,
                include_raw_content=False,
            )
        except Exception as exc:
            message = str(exc)
            if "429" in message or "rate limit" in message.lower():
                raise RateLimitError(f"Tavily rate limit: {message}") from exc
            lowered = message.lower()
            if (
                "401" in message
                or "403" in message
                or "unauthorized" in lowered
                or "invalid api key" in lowered
                or "forbidden" in lowered
            ):
                raise ProviderAuthError(f"Tavily rejected the API key: {message}") from exc
            raise SearchError(f"Tavily search failed for {query!r}: {message}") from exc
        return parse_tavily_payload(payload, query)


def parse_tavily_payload(payload: dict[str, Any], query: str) -> list[SearchResult]:
    """Convert a Tavily response into ``SearchResult`` objects, defensively."""
    results: list[SearchResult] = []
    for item in (payload or {}).get("results", []) or []:
        url = (item.get("url") or "").strip()
        if not url:
            continue
        results.append(
            SearchResult(
                url=url,
                title=(item.get("title") or url).strip(),
                snippet=(item.get("content") or "").strip(),
                score=item.get("score"),
                published_date=item.get("published_date"),
                query=query,
            )
        )
    return results


class Deduplicator:
    """Collapses results that point at the same content.

    Not thread-safe by itself; it is only ever used from the single coroutine
    that merges search results, after the concurrent searches have finished.
    """

    def __init__(self) -> None:
        self._seen_urls: set[str] = set()
        self._seen_titles: list[str] = []

    def check(self, result: SearchResult) -> str | None:
        """Return the reason this result is a duplicate, or ``None`` if it is new."""
        if result.normalized_url in self._seen_urls:
            return "same normalised URL as an earlier result"
        for title in self._seen_titles:
            if titles_are_near_duplicates(title, result.title):
                return f"title nearly identical to an earlier result: {title!r}"
        return None

    def add(self, result: SearchResult) -> None:
        self._seen_urls.add(result.normalized_url)
        self._seen_titles.append(result.title)


async def search_all(
    queries: list[str],
    backend: SearchBackend,
    logger: ExecutionLogger,
    *,
    max_results_per_query: int,
    max_sources_total: int,
) -> list[SearchResult]:
    """Run every query concurrently, then merge and dedupe the results.

    A query that fails is logged and skipped; the run continues on the others.
    Raises ``NoResultsError`` only when nothing usable came back at all.
    """

    async def run_one(query: str) -> tuple[str, list[SearchResult] | Exception]:
        logger.log(
            E.SEARCH_STARTED,
            stage="searching",
            purpose=f"Search the web for: {query}",
            query=query,
            provider=backend.name,
            max_results=max_results_per_query,
        )
        with timer() as elapsed:
            try:
                results = await retry_async(
                    lambda: backend.search(query, max_results_per_query),
                    attempts=3,
                    retry_on=(SearchError, RateLimitError),
                    should_retry=lambda exc: True,
                    retry_after_of=lambda exc: getattr(exc, "retry_after", None),
                    on_retry=lambda attempt, exc, delay: logger.log(
                        E.RATE_LIMIT_HIT if isinstance(exc, RateLimitError) else E.SEARCH_FAILED,
                        stage="searching",
                        status=E.STATUS_WARNING,
                        purpose=f"Search attempt {attempt} failed; retrying in {delay:.1f}s",
                        query=query,
                        attempt=attempt,
                        retry_in_seconds=round(delay, 2),
                        error=str(exc),
                    ),
                )
            except Exception as exc:
                logger.log(
                    E.SEARCH_FAILED,
                    stage="searching",
                    status=E.STATUS_FAILED,
                    purpose=f"Search for {query!r} failed after all retries",
                    query=query,
                    duration_ms=elapsed(),
                    error_type=type(exc).__name__,
                    error=str(exc),
                )
                return query, exc
        logger.log(
            E.SEARCH_COMPLETED,
            stage="searching",
            purpose=f"The search provider returned results for: {query}",
            query=query,
            duration_ms=elapsed(),
            result_count=len(results),
            urls=[r.url for r in results],
        )
        return query, results

    outcomes = await asyncio.gather(*(run_one(q) for q in queries))

    deduper = Deduplicator()
    merged: list[SearchResult] = []
    failures: list[Exception] = []
    for query, outcome in outcomes:
        if isinstance(outcome, Exception):
            failures.append(outcome)
            continue
        for result in outcome:
            reason = deduper.check(result)
            if reason:
                logger.log(
                    E.DUPLICATE_DETECTED,
                    stage="searching",
                    status=E.STATUS_INFO,
                    purpose="Skipped a result the agent already had",
                    url=result.url,
                    title=result.title,
                    reason=reason,
                    from_query=query,
                )
                continue
            if len(merged) >= max_sources_total:
                logger.log(
                    E.SOURCE_REJECTED,
                    stage="searching",
                    status=E.STATUS_INFO,
                    purpose="Dropped a source because the per-run source cap was reached",
                    url=result.url,
                    title=result.title,
                    reason=f"MAX_SOURCES_TOTAL={max_sources_total} already selected",
                )
                continue
            deduper.add(result)
            merged.append(result)

    if not merged:
        # Distinguish "the provider worked and found nothing" from "every query
        # errored". Reporting an authentication failure as "no sources found"
        # sends the user to rewrite their question when the real fix is their
        # API key.
        if failures:
            auth = next((e for e in failures if isinstance(e, ProviderAuthError)), None)
            if auth is not None:
                raise auth
            raise SearchError(
                f"all {len(queries)} searches failed; first error: {failures[0]}",
                user_message=(
                    f"Web search failed for every query. The provider reported: "
                    f"{failures[0]}"
                ),
            )
        raise NoResultsError(
            f"no usable results from {len(queries)} queries",
            user_message=(
                "No web sources were found for that question. Try rephrasing it, "
                "or ask about something with public coverage."
            ),
        )
    return merged
