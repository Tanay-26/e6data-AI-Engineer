"""End-to-end error handling in the orchestrator. MOCKED — fakes throughout.

The contract under test: ``ResearchAgent.run`` never raises. Every failure
comes back as a ``RunResult`` with ``status == "failed"``, a user-facing
message, and a log on disk that explains what happened.
"""

from __future__ import annotations

import httpx
import pytest
import respx

from src.agent import ResearchAgent
from src.config import Config
from src.errors import LLMError, NoResultsError, SearchError
from src.logging_system import events as E
from src.logging_system.reporter import read_jsonl, summarise
from tests.conftest import FakeLLM, FakeSearchBackend, make_result

QUESTION = "What are the differences between columnar and row-based storage engines?"
PLAN_JSON = (
    '{"interpretation":"compare storage layouts",'
    '"information_needed":["how each stores data"],'
    '"search_queries":["columnar vs row storage engines"],'
    '"source_types":["docs"],"how_results_will_be_used":"compare"}'
)
ANSWER = "## Research question\n...\n## Key findings\n- Columnar scans less [1].\n"
PAGE = (
    "<html><body><article><p>" + "Columnar storage engines keep each column together "
    "while row based engines store whole records, which changes how much data a "
    "query must scan and how well the values compress on disk. " * 6
    + "</p></article></body></html>"
)


def _agent(tmp_path, llm, backend) -> ResearchAgent:
    config = Config(
        tavily_api_key="t", gemini_api_key="g", llm_provider="gemini",
        log_dir=tmp_path / "logs", fetch_timeout_seconds=5.0,
        pipeline_deadline_seconds=30.0,
    )
    return ResearchAgent(config, llm=llm, search_backend=backend)


async def test_invalid_input_fails_cleanly_and_is_logged(tmp_path):
    agent = _agent(tmp_path, FakeLLM([PLAN_JSON]), FakeSearchBackend())
    result = await agent.run("   ")
    assert result.status == "failed"
    assert result.error_type == "InputValidationError"
    assert "empty" in result.error.lower()
    events = [e["event"] for e in read_jsonl(result.log_path)]
    assert E.INPUT_REJECTED in events and E.RUN_FAILED in events


async def test_missing_keys_fail_cleanly(tmp_path):
    agent = ResearchAgent(Config(log_dir=tmp_path / "logs"),
                          llm=FakeLLM([PLAN_JSON]), search_backend=FakeSearchBackend())
    result = await agent.run(QUESTION)
    assert result.status == "failed"
    assert "Missing API key" in result.error
    assert result.log_path.exists()


async def test_search_failure_fails_the_run_with_a_friendly_message(tmp_path):
    backend = FakeSearchBackend(error=SearchError("provider is down"))
    result = await _agent(tmp_path, FakeLLM([PLAN_JSON]), backend).run(QUESTION)
    assert result.status == "failed"
    assert isinstance(result.error, str) and result.error
    assert E.SEARCH_FAILED in [e["event"] for e in read_jsonl(result.log_path)]


async def test_zero_search_results_is_reported_not_crashed(tmp_path):
    result = await _agent(tmp_path, FakeLLM([PLAN_JSON]), FakeSearchBackend()).run(QUESTION)
    assert result.status == "failed"
    assert result.error_type == "NoResultsError"
    assert "No web sources were found" in result.error


async def test_all_fetches_failing_still_produces_an_answer_from_snippets(tmp_path):
    backend = FakeSearchBackend(
        {"columnar vs row storage engines": [
            make_result("https://unreachable.example.com/a", "columnar row storage engines",
                        "Columnar storage engines keep each column together while row based "
                        "engines store whole records and scan more data per query.")
        ]}
    )
    agent = _agent(tmp_path, FakeLLM([PLAN_JSON, ANSWER]), backend)
    with respx.mock as mock:
        mock.get(host="unreachable.example.com").mock(side_effect=httpx.ConnectError("refused"))
        result = await agent.run(QUESTION)
    assert result.status == "completed"
    assert result.sources[0].source.status == "snippet_fallback"
    assert "## Sources" in result.answer


async def test_llm_failure_during_synthesis_fails_the_run_gracefully(tmp_path, monkeypatch):
    async def instant(_s):
        return None

    monkeypatch.setattr("asyncio.sleep", instant)

    class PlanThenFail(FakeLLM):
        async def complete(self, **kwargs):
            if kwargs.get("json_mode"):
                return await FakeLLM([PLAN_JSON]).complete(**kwargs)
            raise LLMError("model unavailable")

    backend = FakeSearchBackend(
        {"columnar vs row storage engines": [make_result("https://example.com/a",
                                                         "columnar row storage engines", "snippet")]}
    )
    agent = _agent(tmp_path, PlanThenFail(), backend)
    with respx.mock as mock:
        mock.get("https://example.com/a").mock(return_value=httpx.Response(200, html=PAGE))
        result = await agent.run(QUESTION)
    assert result.status == "failed"
    assert result.error_type == "LLMError"
    assert E.LLM_CALL_FAILED in [e["event"] for e in read_jsonl(result.log_path)]


async def test_a_successful_run_logs_everything_a_stranger_needs(tmp_path):
    backend = FakeSearchBackend(
        {"columnar vs row storage engines": [make_result("https://example.com/a",
                                                         "columnar row storage engines", "snippet")]}
    )
    agent = _agent(tmp_path, FakeLLM([PLAN_JSON, ANSWER]), backend)
    with respx.mock as mock:
        mock.get("https://example.com/a").mock(return_value=httpx.Response(200, html=PAGE))
        result = await agent.run(QUESTION)

    assert result.status == "completed"
    assert result.report_path.exists()
    events = [e["event"] for e in read_jsonl(result.log_path)]
    for required in (E.RUN_STARTED, E.INPUT_RECEIVED, E.PLAN_CREATED, E.SEARCH_STARTED,
                     E.SEARCH_COMPLETED, E.PAGE_RETRIEVAL_STARTED, E.PAGE_RETRIEVED,
                     E.CONTENT_PROCESSED, E.LLM_CALL_STARTED, E.LLM_CALL_COMPLETED,
                     E.CITATION_VERIFIED, E.SUMMARY_GENERATED, E.RUN_COMPLETED):
        assert required in events, f"{required} missing from the trace"

    stats = summarise(read_jsonl(result.log_path))
    assert stats["status"] == "completed"
    assert stats["total_duration_ms"] > 0
    assert stats["total_tokens"] == 300            # two calls, 150 tokens each
    assert set(stats["stage_ms"]) >= {"planning", "searching", "fetching", "summarising"}


async def test_progress_callback_reports_every_stage(tmp_path):
    seen: list[tuple[str, str]] = []
    backend = FakeSearchBackend(
        {"columnar vs row storage engines": [make_result("https://example.com/a",
                                                         "columnar row storage engines", "snippet")]}
    )
    agent = _agent(tmp_path, FakeLLM([PLAN_JSON, ANSWER]), backend)
    with respx.mock as mock:
        mock.get("https://example.com/a").mock(return_value=httpx.Response(200, html=PAGE))
        await agent.run(QUESTION, progress=lambda s, st, d: seen.append((s, st)))
    stages = [s for s, _ in seen]
    for stage in E.STAGES:
        assert stage in stages


async def test_run_never_raises_even_when_a_stage_explodes(tmp_path):
    class Exploding(FakeSearchBackend):
        async def search(self, query, max_results):
            raise RuntimeError("something nobody anticipated")

    result = await _agent(tmp_path, FakeLLM([PLAN_JSON]), Exploding()).run(QUESTION)
    assert result.status == "failed"
    assert result.log_path.exists()


async def test_a_hung_model_cannot_hang_the_run_forever(tmp_path):
    """The pipeline deadline must cover the LLM stages, not only the fetches.

    Found live on 2026-12-02: a Gemini synthesis call sat with no response for
    16 minutes. The deadline only wrapped page retrieval, so the run never
    ended and the UI spun indefinitely.
    """
    import asyncio

    class HangingLLM(FakeLLM):
        async def complete(self, **kwargs):
            if kwargs.get("json_mode"):
                return await FakeLLM([PLAN_JSON]).complete(**kwargs)
            await asyncio.sleep(3600)          # never returns

    config = Config(
        tavily_api_key="t", gemini_api_key="g", llm_provider="gemini",
        log_dir=tmp_path / "logs", fetch_timeout_seconds=1.0,
        pipeline_deadline_seconds=2.0,
    )
    backend = FakeSearchBackend(
        {"columnar vs row storage engines": [make_result("https://example.com/a",
                                                         "columnar row storage engines", "snippet")]}
    )
    agent = ResearchAgent(config, llm=HangingLLM(), search_backend=backend)
    with respx.mock as mock:
        mock.get("https://example.com/a").mock(return_value=httpx.Response(200, html=PAGE))
        result = await asyncio.wait_for(agent.run(QUESTION), timeout=30)

    assert result.status == "failed"
    assert result.error_type == "DeadlineExceeded"
    assert "did not respond" in result.error
    assert E.RUN_FAILED in [e["event"] for e in read_jsonl(result.log_path)]
