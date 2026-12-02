"""Concurrent page retrieval and main-content extraction.

Pages are independent of each other, so they are fetched concurrently — but
behind a ``Semaphore``, which bounds how many sockets are open at once, keeps
memory flat, and is basic politeness to the hosts being read.

A failed fetch is never fatal: the source degrades to the search snippet, which
is still citable, and the failure is logged with its reason.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Any

import httpx

from .logging_system import events as E
from .logging_system.logger import ExecutionLogger, excerpt
from .search import SearchResult
from .utils import retry_async, strip_control_chars, timer

USER_AGENT = (
    "Mozilla/5.0 (compatible; ResearchAgent/1.0; +local research assistant)"
)
#: Anything larger than this is truncated rather than held in memory.
MAX_PAGE_BYTES = 2_000_000
#: Below this, extraction is treated as having failed.
MIN_USEFUL_CHARS = 200
#: Status codes worth trying again; 404/403 are not.
RETRYABLE_STATUS = {408, 425, 429, 500, 502, 503, 504}


@dataclass(slots=True)
class FetchedSource:
    """A source after the fetch stage, successful or degraded."""

    result: SearchResult
    content: str
    #: "fetched", "snippet_fallback"
    status: str
    http_status: int | None = None
    content_type: str = ""
    error: str | None = None
    final_url: str | None = None
    duration_ms: float = 0.0

    @property
    def url(self) -> str:
        return self.result.url

    @property
    def title(self) -> str:
        return self.result.title

    @property
    def content_length(self) -> int:
        return len(self.content)


class _HTTPStatusRetry(Exception):
    """Internal signal that a response is worth retrying."""

    def __init__(self, status: int, retry_after: float | None) -> None:
        super().__init__(f"HTTP {status}")
        self.status = status
        self.retry_after = retry_after


def _parse_retry_after(value: str | None) -> float | None:
    if not value:
        return None
    try:
        return max(0.0, float(value))
    except ValueError:
        return None  # HTTP-date form: fall back to computed backoff


def extract_main_text(html: str, url: str) -> str:
    """Extract readable article text from HTML, or ``""`` if there is none."""
    import trafilatura

    text = trafilatura.extract(
        html,
        url=url,
        include_comments=False,
        include_tables=True,
        favor_precision=True,
    )
    return strip_control_chars(text or "").strip()


async def fetch_one(
    client: httpx.AsyncClient,
    source: SearchResult,
    logger: ExecutionLogger,
    *,
    semaphore: asyncio.Semaphore,
    timeout: float,
) -> FetchedSource:
    """Fetch and extract one page; degrade to the search snippet on failure."""

    def degrade(reason: str, *, http_status: int | None = None, duration_ms: float = 0.0) -> FetchedSource:
        logger.log(
            E.PAGE_RETRIEVAL_FAILED,
            stage="fetching",
            status=E.STATUS_WARNING,
            purpose=f"Could not read {source.url}; falling back to the search snippet",
            url=source.url,
            title=source.title,
            http_status=http_status,
            reason=reason,
            duration_ms=duration_ms,
            fallback="search snippet",
            snippet_length=len(source.snippet),
        )
        return FetchedSource(
            result=source,
            content=source.snippet,
            status="snippet_fallback",
            http_status=http_status,
            error=reason,
            duration_ms=duration_ms,
        )

    async with semaphore:
        logger.log(
            E.PAGE_RETRIEVAL_STARTED,
            stage="fetching",
            purpose=f"Download the page so its full text can be analysed: {source.title}",
            url=source.url,
            timeout_seconds=timeout,
        )
        with timer() as elapsed:
            async def attempt() -> httpx.Response:
                response = await client.get(source.url, timeout=timeout)
                if response.status_code in RETRYABLE_STATUS:
                    raise _HTTPStatusRetry(
                        response.status_code,
                        _parse_retry_after(response.headers.get("retry-after")),
                    )
                return response

            try:
                response = await retry_async(
                    attempt,
                    attempts=3,
                    retry_on=(_HTTPStatusRetry, httpx.TimeoutException, httpx.TransportError),
                    retry_after_of=lambda exc: getattr(exc, "retry_after", None),
                    on_retry=lambda attempt_no, exc, delay: logger.log(
                        E.RATE_LIMIT_HIT
                        if getattr(exc, "status", None) == 429
                        else E.PAGE_RETRIEVAL_FAILED,
                        stage="fetching",
                        status=E.STATUS_WARNING,
                        purpose=f"Attempt {attempt_no} for this page failed; retrying in {delay:.1f}s",
                        url=source.url,
                        attempt=attempt_no,
                        retry_in_seconds=round(delay, 2),
                        error=str(exc),
                    ),
                )
            except _HTTPStatusRetry as exc:
                return degrade(f"HTTP {exc.status} after retries", http_status=exc.status, duration_ms=elapsed())
            except httpx.TimeoutException:
                return degrade(f"timed out after {timeout}s", duration_ms=elapsed())
            except httpx.TooManyRedirects:
                return degrade("redirect loop", duration_ms=elapsed())
            except ssl_errors() as exc:
                return degrade(f"TLS/SSL failure: {exc}", duration_ms=elapsed())
            except httpx.HTTPError as exc:
                return degrade(f"{type(exc).__name__}: {exc}", duration_ms=elapsed())

            if response.status_code >= 400:
                return degrade(
                    f"HTTP {response.status_code} (not retried)",
                    http_status=response.status_code,
                    duration_ms=elapsed(),
                )

            content_type = (response.headers.get("content-type") or "").split(";")[0].strip()
            if content_type and "html" not in content_type and "text" not in content_type:
                return degrade(
                    f"unsupported content type {content_type!r}",
                    http_status=response.status_code,
                    duration_ms=elapsed(),
                )

            body = response.content[:MAX_PAGE_BYTES]
            truncated = len(response.content) > MAX_PAGE_BYTES
            try:
                html = body.decode(response.encoding or "utf-8", errors="replace")
            except (LookupError, UnicodeDecodeError):
                html = body.decode("utf-8", errors="replace")

            text = await asyncio.to_thread(extract_main_text, html, source.url)
            if len(text) < MIN_USEFUL_CHARS:
                return degrade(
                    f"main-content extraction produced only {len(text)} characters",
                    http_status=response.status_code,
                    duration_ms=elapsed(),
                )

            duration_ms = elapsed()

        logger.log(
            E.PAGE_RETRIEVED,
            stage="fetching",
            purpose=f"Read the page and extracted its main text: {source.title}",
            url=source.url,
            final_url=str(response.url),
            title=source.title,
            http_status=response.status_code,
            content_type=content_type,
            content_length=len(text),
            page_bytes=len(response.content),
            truncated=truncated,
            duration_ms=duration_ms,
            content_excerpt=excerpt(text),
        )
        return FetchedSource(
            result=source,
            content=text,
            status="fetched",
            http_status=response.status_code,
            content_type=content_type,
            final_url=str(response.url),
            duration_ms=duration_ms,
        )


def ssl_errors() -> tuple[type[BaseException], ...]:
    """SSL-related exception types, as a tuple usable in ``except``."""
    import ssl

    return (ssl.SSLError, ssl.SSLCertVerificationError)


async def fetch_all(
    sources: list[SearchResult],
    logger: ExecutionLogger,
    *,
    concurrency: int,
    timeout: float,
    client: httpx.AsyncClient | None = None,
) -> list[FetchedSource]:
    """Fetch every source concurrently, bounded by ``concurrency``."""
    semaphore = asyncio.Semaphore(concurrency)
    owns_client = client is None
    client = client or httpx.AsyncClient(
        follow_redirects=True,
        headers={"User-Agent": USER_AGENT, "Accept": "text/html,application/xhtml+xml"},
        timeout=timeout,
        max_redirects=5,
    )
    try:
        return list(
            await asyncio.gather(
                *(
                    fetch_one(client, source, logger, semaphore=semaphore, timeout=timeout)
                    for source in sources
                )
            )
        )
    finally:
        if owns_client:
            await client.aclose()
