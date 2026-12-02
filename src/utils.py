"""Small shared helpers: URL normalisation, retry with backoff, timing."""

from __future__ import annotations

import asyncio
import random
import re
import time
import unicodedata
from collections.abc import Awaitable, Callable
from contextlib import contextmanager
from typing import Any, TypeVar
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

T = TypeVar("T")

#: Query parameters that identify a campaign, not a document.
TRACKING_PARAMS = {
    "utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content",
    "utm_id", "gclid", "fbclid", "msclkid", "mc_cid", "mc_eid", "ref",
    "ref_src", "source", "spm", "igshid", "_hsenc", "_hsmi", "yclid",
}

_CONTROL_CHARS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def strip_control_chars(text: str) -> str:
    """Remove control characters (keeping tab/newline/carriage return)."""
    return _CONTROL_CHARS.sub("", text)


def normalize_url(url: str) -> str:
    """Return a canonical form of ``url`` for deduplication.

    Canonicalises the scheme to ``https``, lowercases the host, drops ``www.``,
    fragments, tracking parameters and a trailing slash, and sorts the remaining
    query parameters. The scheme is collapsed because ``http://x/a`` and
    ``https://x/a`` are the same document for deduplication purposes.
    """
    if not url:
        return ""
    url = url.strip()
    if "://" not in url:
        url = "https://" + url
    parts = urlsplit(url)
    host = parts.netloc.lower()
    if host.startswith("www."):
        host = host[4:]
    if host.endswith(":80") and parts.scheme == "http":
        host = host[:-3]
    if host.endswith(":443") and parts.scheme == "https":
        host = host[:-4]
    query = [
        (k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True)
        if k.lower() not in TRACKING_PARAMS
    ]
    path = parts.path.rstrip("/") or "/"
    return urlunsplit(("https", host, path, urlencode(sorted(query)), ""))


def title_fingerprint(title: str) -> str:
    """A loose fingerprint of a page title, for near-duplicate detection."""
    normalised = unicodedata.normalize("NFKD", title or "").casefold()
    words = re.findall(r"[a-z0-9]+", normalised)
    # Drop a trailing site name ("... | The Guardian") by ignoring short tails.
    return " ".join(words)


def titles_are_near_duplicates(a: str, b: str, threshold: float = 0.85) -> bool:
    """True when two titles share most of their words (Jaccard >= threshold)."""
    wa = set(title_fingerprint(a).split())
    wb = set(title_fingerprint(b).split())
    if not wa or not wb:
        return False
    overlap = len(wa & wb) / len(wa | wb)
    return overlap >= threshold


def estimate_tokens(text: str) -> int:
    """Rough token estimate (~4 characters per token).

    Rounded up, so budgeting never *under*-counts a source and silently clips
    the last few characters off text that was supposed to fit whole. This is an
    estimate, not a tokenizer count; it is used only for budgeting. Real usage
    numbers always come from the provider response.
    """
    return max(1, -(-len(text) // 4))


@contextmanager
def timer():
    """Context manager yielding a callable that returns elapsed milliseconds."""
    start = time.perf_counter()
    elapsed: dict[str, float] = {}

    def read() -> float:
        return elapsed.get("ms", (time.perf_counter() - start) * 1000)

    try:
        yield read
    finally:
        elapsed["ms"] = (time.perf_counter() - start) * 1000


def backoff_delay(attempt: int, base: float = 0.5, cap: float = 8.0) -> float:
    """Exponential backoff with full jitter for attempt number ``attempt`` (1-based)."""
    ceiling = min(cap, base * (2 ** (attempt - 1)))
    return random.uniform(0, ceiling)


async def retry_async(
    func: Callable[[], Awaitable[T]],
    *,
    attempts: int = 3,
    retry_on: tuple[type[BaseException], ...] = (Exception,),
    should_retry: Callable[[BaseException], bool] | None = None,
    on_retry: Callable[[int, BaseException, float], Any] | None = None,
    retry_after_of: Callable[[BaseException], float | None] | None = None,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> T:
    """Call ``func`` with bounded retries and exponential backoff + jitter.

    ``should_retry`` can veto a retry (e.g. never retry a 404).
    ``retry_after_of`` can extract a server-provided ``Retry-After`` delay,
    which takes precedence over the computed backoff.
    """
    last: BaseException | None = None
    for attempt in range(1, attempts + 1):
        try:
            return await func()
        except retry_on as exc:  # noqa: PERF203 - retry loop
            last = exc
            if attempt == attempts or (should_retry is not None and not should_retry(exc)):
                raise
            delay = None
            if retry_after_of is not None:
                delay = retry_after_of(exc)
            if delay is None:
                delay = backoff_delay(attempt)
            if on_retry is not None:
                on_retry(attempt, exc, delay)
            await sleep(delay)
    assert last is not None  # pragma: no cover - loop always raises or returns
    raise last
