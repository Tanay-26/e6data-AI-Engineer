"""Regression test for the cross-event-loop client bug. MOCKED — no network.

Symptom seen in the Phase 2 batch: the first LLM call of every run *after the
first* failed instantly with "Connection error" and then succeeded on retry —
16 of 17 runs at the time of diagnosis, never the first run.

Cause: ``run_sync`` uses ``asyncio.run()``, which creates and closes a new
event loop per run, while ``ResearchAgent`` cached one provider client whose
``httpx`` connection pool holds sockets bound to the loop that opened them.

The fake client here reproduces that contract exactly — it refuses any call
made from a different event loop than the one it was first used on — without
touching the network. On v1.0-phase1 the second run logs a retry; after the
fix it does not.
"""

from __future__ import annotations

import asyncio
import json

import httpx
import respx

from src.agent import ResearchAgent
from src.config import Config
from src.llm.base import LLMClient, LLMResponse
from src.logging_system import events as E
from src.logging_system.reporter import read_jsonl
from tests.conftest import FakeSearchBackend, make_result

QUESTION = "What are the differences between columnar and row-based storage engines?"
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

#: How many clients the factory has built, so the test can see rebuilding.
BUILT: list["LoopBoundLLM"] = []


class LoopBoundLLM(LLMClient):
    """Fails when used from a different event loop than the one that opened it.

    This is the behaviour of an ``httpx.AsyncClient`` connection pool whose
    sockets were created on a now-closed loop.
    """

    provider = "loopbound"

    def __init__(self) -> None:
        super().__init__("loopbound-model")
        self.bound_loop_id: int | None = None
        self.replies = [PLAN_JSON, ANSWER]

    async def complete(self, *, system: str, user: str, temperature: float = 0.2,
                       max_output_tokens: int = 4096, json_mode: bool = False) -> LLMResponse:
        loop_id = id(asyncio.get_running_loop())
        if self.bound_loop_id is None:
            self.bound_loop_id = loop_id
        elif loop_id != self.bound_loop_id:
            # Exactly what the Groq/httpx stack raised in production.
            from src.errors import LLMError

            raise LLMError("Groq call failed: Connection error.")
        text = PLAN_JSON if json_mode else ANSWER
        return LLMResponse(text=text, provider=self.provider, model=self.model,
                           latency_ms=1.0, prompt_tokens=10, completion_tokens=5,
                           total_tokens=15)


def _build(_config: Config) -> LoopBoundLLM:
    client = LoopBoundLLM()
    BUILT.append(client)
    return client


def test_consecutive_runs_do_not_reuse_a_client_from_a_closed_loop(tmp_path, monkeypatch):
    """Two back-to-back run_sync() calls must produce zero connection retries."""
    BUILT.clear()
    monkeypatch.setattr("src.agent.build_llm_client", _build)

    config = Config(tavily_api_key="t", gemini_api_key="g", llm_provider="gemini",
                    log_dir=tmp_path / "logs", fetch_timeout_seconds=5.0,
                    pipeline_deadline_seconds=30.0)
    backend = FakeSearchBackend(
        {"columnar vs row storage engines": [
            make_result("https://example.com/a", "columnar row storage engines", "snippet")]}
    )
    agent = ResearchAgent(config, search_backend=backend)

    statuses, retry_counts = [], []
    with respx.mock as mock:
        mock.get("https://example.com/a").mock(return_value=httpx.Response(200, html=PAGE))
        for _ in range(2):
            result = agent.run_sync(QUESTION)
            statuses.append(result.status)
            records = read_jsonl(result.log_path)
            retry_counts.append(
                len([r for r in records
                     if r["event"] in (E.LLM_RETRY, E.RATE_LIMIT_HIT)
                     and "Connection error" in str(r.get("error", ""))])
            )

    assert statuses == ["completed", "completed"]
    # The heart of the regression: the second run must not pay a retry.
    assert retry_counts == [0, 0], (
        f"second run retried a dead-loop connection: {retry_counts}"
    )
    # It is rebuilt rather than reused, which is how the retry is avoided.
    assert len(BUILT) == 2


def test_client_is_reused_within_a_single_run(tmp_path, monkeypatch):
    """Per-loop caching must not become per-call: one run, one client."""
    BUILT.clear()
    monkeypatch.setattr("src.agent.build_llm_client", _build)

    config = Config(tavily_api_key="t", gemini_api_key="g", llm_provider="gemini",
                    log_dir=tmp_path / "logs", fetch_timeout_seconds=5.0,
                    pipeline_deadline_seconds=30.0)
    backend = FakeSearchBackend(
        {"columnar vs row storage engines": [
            make_result("https://example.com/a", "columnar row storage engines", "snippet")]}
    )
    agent = ResearchAgent(config, search_backend=backend)
    with respx.mock as mock:
        mock.get("https://example.com/a").mock(return_value=httpx.Response(200, html=PAGE))
        result = agent.run_sync(QUESTION)

    assert result.status == "completed"
    # Planning and synthesis are two calls; they must share one client.
    assert len(BUILT) == 1


def test_an_injected_client_is_never_discarded(tmp_path):
    """A client passed in by the caller stays put, even across loops."""
    from tests.conftest import FakeLLM

    injected = FakeLLM([PLAN_JSON, ANSWER])
    config = Config(tavily_api_key="t", gemini_api_key="g", llm_provider="gemini",
                    log_dir=tmp_path / "logs", pipeline_deadline_seconds=30.0)
    backend = FakeSearchBackend(
        {"columnar vs row storage engines": [
            make_result("https://example.com/a", "columnar row storage engines", "snippet")]}
    )
    agent = ResearchAgent(config, llm=injected, search_backend=backend)
    with respx.mock as mock:
        mock.get("https://example.com/a").mock(return_value=httpx.Response(200, html=PAGE))
        agent.run_sync(QUESTION)
        agent.run_sync(QUESTION)
    assert agent._llm is injected
