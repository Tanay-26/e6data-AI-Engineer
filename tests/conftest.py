"""Shared fixtures.

Everything in this suite is MOCKED unless a test is marked ``@pytest.mark.live``.
Mocked tests never open a socket: search responses come from saved fixture
payloads and the LLM is a fake object. The whole suite is expected to pass with
no API keys configured.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from src.config import Config
from src.fetcher import FetchedSource
from src.llm.base import LLMClient, LLMResponse
from src.logging_system.logger import ExecutionLogger
from src.search import SearchResult

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture(autouse=True)
def _no_real_keys(monkeypatch):
    """Guarantee mocked tests cannot accidentally use a developer's real keys."""
    for name in ("TAVILY_API_KEY", "GEMINI_API_KEY", "GROQ_API_KEY", "LLM_PROVIDER"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def config(tmp_path) -> Config:
    """A valid config pointing at a temporary log directory."""
    return Config(
        tavily_api_key="test-tavily-key",
        gemini_api_key="test-gemini-key",
        llm_provider="gemini",
        log_dir=tmp_path / "logs",
        pipeline_deadline_seconds=30.0,
        fetch_timeout_seconds=5.0,
    )


@pytest.fixture
def logger(tmp_path) -> ExecutionLogger:
    log = ExecutionLogger(runs_dir=tmp_path / "runs")
    yield log
    log.close()


@pytest.fixture
def tavily_payload() -> dict:
    return json.loads((FIXTURES / "tavily_search_response.json").read_text())


@pytest.fixture
def injection_html() -> str:
    return (FIXTURES / "injection_page.html").read_text()


def make_result(url: str, title: str = "A title", snippet: str = "snippet text", **kw) -> SearchResult:
    return SearchResult(url=url, title=title, snippet=snippet, **kw)


def make_fetched(
    url: str = "https://example.com/a",
    title: str = "A title",
    content: str = "content " * 100,
    status: str = "fetched",
    score: float | None = 0.9,
) -> FetchedSource:
    return FetchedSource(
        result=SearchResult(url=url, title=title, snippet="snippet", score=score),
        content=content,
        status=status,
    )


class FakeLLM(LLMClient):
    """An LLM that returns scripted replies. No network, no SDK."""

    provider = "fake"

    def __init__(self, replies: list[str] | None = None, *, error: Exception | None = None,
                 model: str = "fake-model-1") -> None:
        super().__init__(model)
        self.replies = list(replies or ["a reply"])
        self.error = error
        self.calls: list[dict] = []

    async def complete(self, *, system: str, user: str, temperature: float = 0.2,
                       max_output_tokens: int = 4096, json_mode: bool = False) -> LLMResponse:
        self.calls.append(
            {"system": system, "user": user, "json_mode": json_mode,
             "temperature": temperature}
        )
        if self.error is not None:
            raise self.error
        text = self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]
        return LLMResponse(
            text=text,
            provider=self.provider,
            model=self.model,
            latency_ms=1.0,
            prompt_tokens=100,
            completion_tokens=50,
            total_tokens=150,
            estimated_cost_usd=None,
            usage_note="no verified published price recorded for fake:fake-model-1",
        )


class FlakyLLM(FakeLLM):
    """Fails ``failures`` times, then succeeds. Used to test retry behaviour."""

    def __init__(self, failures: int, exc: Exception, reply: str = "ok [1]") -> None:
        super().__init__([reply])
        self.failures = failures
        self.exc = exc
        self.attempts = 0

    async def complete(self, **kwargs):
        self.attempts += 1
        if self.attempts <= self.failures:
            raise self.exc
        return await super().complete(**kwargs)


class FakeSearchBackend:
    """Returns scripted search results, or raises. No network."""

    name = "fake"

    def __init__(self, by_query: dict[str, list[SearchResult]] | None = None,
                 *, error: Exception | None = None) -> None:
        self.by_query = by_query or {}
        self.error = error
        self.queries: list[str] = []

    async def search(self, query: str, max_results: int) -> list[SearchResult]:
        self.queries.append(query)
        if self.error is not None:
            raise self.error
        return self.by_query.get(query, [])[:max_results]
