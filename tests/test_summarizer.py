"""Summary generation, LLM failure and retry. MOCKED — FakeLLM, no network."""

from __future__ import annotations

import pytest

from src.errors import LLMError, RateLimitError
from src.logging_system import events as E
from src.planner import create_plan, heuristic_queries
from src.processor import process_sources
from src.summarizer import build_user_prompt, summarise
from tests.conftest import FakeLLM, FlakyLLM, make_fetched

QUESTION = "What are the differences between columnar and row-based storage engines?"
GOOD_ANSWER = """## Research question
...
## Key findings
- Columnar engines scan fewer bytes [1].
## Conclusion
Use the right one [1]."""


@pytest.fixture
def processed(logger):
    return process_sources(
        QUESTION,
        [make_fetched(content="columnar row based storage engines differences " * 60)],
        logger, max_content_tokens=5000,
    )


async def test_summary_is_generated_and_sources_section_is_appended(logger, processed):
    llm = FakeLLM([GOOD_ANSWER])
    result = await summarise(QUESTION, processed, llm, logger)
    assert "## Sources" in result.full_text
    assert f"]({processed[0].url})" in result.sources_section     # clickable markdown link
    assert logger.events_of(E.SUMMARY_GENERATED)


async def test_usage_and_timing_are_logged(logger, processed):
    await summarise(QUESTION, processed, FakeLLM([GOOD_ANSWER]), logger)
    event = logger.events_of(E.LLM_CALL_COMPLETED)[0]
    assert event["prompt_tokens"] == 100
    assert event["completion_tokens"] == 50
    assert event["duration_ms"] is not None
    assert event["model"] == "fake-model-1"


async def test_llm_failure_after_retries_raises_and_is_logged(logger, processed, monkeypatch):
    _no_sleep(monkeypatch)
    llm = FakeLLM(error=LLMError("provider down"))
    with pytest.raises(LLMError):
        await summarise(QUESTION, processed, llm, logger)
    assert logger.events_of(E.LLM_CALL_FAILED)
    assert len(logger.events_of(E.LLM_RETRY)) == 2       # 3 attempts, 2 retries


async def test_transient_failure_is_retried_then_succeeds(logger, processed, monkeypatch):
    _no_sleep(monkeypatch)
    llm = FlakyLLM(1, LLMError("hiccup"), reply=GOOD_ANSWER)
    result = await summarise(QUESTION, processed, llm, logger)
    assert llm.attempts == 2
    assert result.llm_response.retries == 1
    assert logger.events_of(E.LLM_RETRY)


async def test_rate_limit_is_logged_as_rate_limit_not_a_generic_retry(logger, processed, monkeypatch):
    _no_sleep(monkeypatch)
    llm = FlakyLLM(1, RateLimitError("429", retry_after=0.0), reply=GOOD_ANSWER)
    await summarise(QUESTION, processed, llm, logger)
    assert logger.events_of(E.RATE_LIMIT_HIT)


async def test_empty_model_reply_is_an_error_not_an_empty_answer(logger, processed, monkeypatch):
    _no_sleep(monkeypatch)

    class EmptyLLM(FakeLLM):
        async def complete(self, **kwargs):
            raise LLMError("Gemini returned an empty response (finish reason: MAX_TOKENS)")

    with pytest.raises(LLMError):
        await summarise(QUESTION, processed, EmptyLLM(), logger)


async def test_malformed_plan_json_falls_back_to_heuristic_queries():
    plan, response, failure = await create_plan(QUESTION, FakeLLM(["not json at all {{{"]))
    assert plan.origin == "heuristic_fallback"
    assert failure == "llm_returned_unparseable_json"
    assert plan.search_queries == heuristic_queries(QUESTION, 5)
    assert response is not None          # the call happened and is still logged


async def test_plan_json_wrapped_in_markdown_fences_is_recovered():
    reply = '```json\n{"interpretation":"x","information_needed":["a"],' \
            '"search_queries":["q1","q2"],"source_types":["docs"],' \
            '"how_results_will_be_used":"y"}\n```'
    plan, _, failure = await create_plan(QUESTION, FakeLLM([reply]))
    assert failure is None
    assert plan.origin == "llm"
    assert plan.search_queries == ["q1", "q2"]


async def test_plan_with_no_queries_falls_back():
    plan, _, failure = await create_plan(QUESTION, FakeLLM(['{"search_queries": []}']))
    assert failure == "llm_plan_contained_no_search_queries"
    assert plan.search_queries


async def test_plan_llm_failure_falls_back_without_raising():
    plan, response, failure = await create_plan(QUESTION, FakeLLM(error=LLMError("down")))
    assert response is None
    assert failure.startswith("llm_call_failed")
    assert plan.search_queries


def test_prompt_puts_the_question_outside_the_untrusted_fence(processed):
    prompt = build_user_prompt(QUESTION, processed)
    question_at = prompt.index(QUESTION)
    fence_at = prompt.index("<<<BEGIN_UNTRUSTED_SOURCE_1>>>")
    assert question_at < fence_at


def _no_sleep(monkeypatch):
    async def instant(_seconds):
        return None

    monkeypatch.setattr("asyncio.sleep", instant)


async def test_planning_retries_a_transient_failure_before_falling_back(monkeypatch, logger):
    """A single 429 on the planning call must not end the run.

    Free-tier providers rate-limit per minute; without this retry the first
    LLM call of a run fails outright and the agent falls back to generic
    heuristic queries.
    """
    _no_sleep(monkeypatch)
    llm = FlakyLLM(1, RateLimitError("429 slow down", retry_after=0.0),
                   reply='{"interpretation":"x","information_needed":["a"],'
                         '"search_queries":["q1","q2"],"source_types":["docs"],'
                         '"how_results_will_be_used":"y"}')
    plan, response, failure = await create_plan(QUESTION, llm, logger=logger)
    assert llm.attempts == 2
    assert failure is None
    assert plan.origin == "llm"
    assert plan.search_queries == ["q1", "q2"]
    assert logger.events_of(E.RATE_LIMIT_HIT)


async def test_planning_gives_up_after_bounded_retries(monkeypatch, logger):
    _no_sleep(monkeypatch)
    llm = FakeLLM(error=RateLimitError("429", retry_after=0.0))
    plan, response, failure = await create_plan(QUESTION, llm, logger=logger)
    assert response is None
    assert failure.startswith("llm_call_failed")
    assert plan.origin == "heuristic_fallback"
    assert len(logger.events_of(E.RATE_LIMIT_HIT)) == 2     # 3 attempts, 2 retries


async def test_a_truncated_answer_is_flagged_not_shipped_as_complete(logger, processed):
    """A model that hits its output cap produces a half-answer.

    Found live on 2026-12-02: an OpenRouter run returned exactly 4,096
    completion tokens, cut off mid-sentence, missing Comparisons, Limitations
    and Conclusion — and the run reported success, because citation
    verification only checks that the markers present are valid.
    """
    from src.llm.base import LLMResponse

    class TruncatingLLM(FakeLLM):
        async def complete(self, **kwargs):
            return LLMResponse(
                text="## Research question\nQ\n## Executive summary\nS\n"
                     "## Key findings\n- a [1]\n## Detailed explanation\ncut off mid-sen",
                provider="fake", model="fake-model-1", latency_ms=1.0,
                prompt_tokens=100, completion_tokens=4096, finish_reason="length",
            )

    result = await summarise(QUESTION, processed, TruncatingLLM(), logger)
    assert result.truncated is True
    assert "Conclusion" in result.missing_sections
    warnings = [e for e in logger.events_of(E.SUMMARY_GENERATED)
                if e["status"] == E.STATUS_WARNING]
    assert warnings, "an incomplete answer must be logged as a warning"
    assert warnings[0]["finish_reason"] == "length"


async def test_a_complete_answer_is_not_flagged(logger, processed):
    full = ("## Research question\nQ\n## Executive summary\nS\n## Key findings\n"
            "- a [1]\n## Detailed explanation\nD\n## Conclusion\nC\n")
    result = await summarise(QUESTION, processed, FakeLLM([full]), logger)
    assert result.truncated is False
    assert result.missing_sections == []
