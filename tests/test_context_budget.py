"""Adaptive context budgeting and shrink-and-retry. MOCKED — no network.

Evidence from the Phase 2 batch of 25 live runs: 6 runs failed and every one
of them was a provider token-limit error (2 x HTTP 413 per-minute, 4 x HTTP 429
per-day). T07 and T10 both reached the synthesis call with the content budget
fully spent at 4,998 tokens and were rejected with
``Limit 8000, Requested 8100``.
"""

from __future__ import annotations

import pytest

from src.config import Config
from src.errors import ContextTooLargeError, LLMError
from src.logging_system import events as E
from src.processor import process_sources
from src.summarizer import SHRINK_FACTORS, shrink, summarise
from src.utils import estimate_tokens
from tests.conftest import FakeLLM, make_fetched

QUESTION = "What are the differences between columnar and row-based storage engines?"
ANSWER = "## Key findings\n- Columnar scans less [1].\n- Rows update faster [2].\n"


@pytest.fixture
def processed(logger):
    return process_sources(
        QUESTION,
        [make_fetched(url=f"https://s{i}.com/p", title="columnar row storage engines",
                      content="columnar row based storage engines differences " * 300)
         for i in range(3)],
        logger, max_content_tokens=5000,
    )


# --------------------------------------------------------- proactive budget
def test_effective_budget_respects_the_providers_ceiling():
    """The operator asks for 12,000 but the provider only allows 8,000/minute."""
    cfg = Config(max_content_tokens=12_000, provider_token_limit=8_000,
                 output_reserve_tokens=3_200)
    assert cfg.effective_content_budget == 4_800


def test_effective_budget_never_exceeds_what_was_asked_for():
    cfg = Config(max_content_tokens=2_000, provider_token_limit=100_000)
    assert cfg.effective_content_budget == 2_000


def test_effective_budget_has_a_floor():
    cfg = Config(max_content_tokens=50_000, provider_token_limit=1_000,
                 output_reserve_tokens=5_000)
    assert cfg.effective_content_budget == 500


def test_default_budget_is_below_the_size_that_failed_in_production():
    """T07/T10 failed with 4,998 content tokens; the default must sit under it."""
    assert Config().effective_content_budget < 4_998


# --------------------------------------------------------- reactive shrink
def test_shrink_cuts_content_but_never_renumbers_sources(processed):
    smaller = shrink(processed, 0.5)
    assert [s.index for s in smaller] == [s.index for s in processed]
    assert [s.url for s in smaller] == [s.url for s in processed]
    for before, after in zip(processed, smaller):
        assert len(after.content) < len(before.content)


class RejectsUntilSmallEnough(FakeLLM):
    """Mimics Groq: rejects any request above ``ceiling`` content tokens."""

    def __init__(self, ceiling: int) -> None:
        super().__init__([ANSWER])
        self.ceiling = ceiling
        self.seen_sizes: list[int] = []

    async def complete(self, **kwargs):
        size = estimate_tokens(kwargs["user"])
        self.seen_sizes.append(size)
        if size > self.ceiling:
            raise ContextTooLargeError(
                f"Groq rejected the request as too large: Error code: 413 - "
                f"Limit 8000, Requested {size + 4096}"
            )
        return await super().complete(**kwargs)


async def test_oversized_request_is_shrunk_and_retried_instead_of_failing(logger, processed):
    full = estimate_tokens(" ".join(p.content for p in processed))
    llm = RejectsUntilSmallEnough(ceiling=int(full * 0.7))

    result = await summarise(QUESTION, processed, llm, logger)

    assert result.answer                      # the run produced an answer
    assert result.context_scale == SHRINK_FACTORS[0]
    assert llm.seen_sizes[1] < llm.seen_sizes[0]

    event = logger.events_of(E.CONTEXT_REDUCED)[0]
    assert event["status"] == E.STATUS_WARNING
    assert event["content_tokens_after"] < event["content_tokens_before"]
    assert event["sources_kept"] == len(processed)
    assert "413" in event["provider_error"]


async def test_shrinking_escalates_through_every_factor(logger, processed):
    llm = RejectsUntilSmallEnough(ceiling=1)      # never small enough
    with pytest.raises(ContextTooLargeError):
        await summarise(QUESTION, processed, llm, logger)
    assert len(logger.events_of(E.CONTEXT_REDUCED)) == len(SHRINK_FACTORS)
    assert len(llm.seen_sizes) == len(SHRINK_FACTORS) + 1


async def test_all_sources_remain_citable_after_a_shrink(logger, processed):
    full = estimate_tokens(" ".join(p.content for p in processed))
    llm = RejectsUntilSmallEnough(ceiling=int(full * 0.7))
    result = await summarise(QUESTION, processed, llm, logger)
    for item in processed:
        assert item.url in result.sources_section
    assert result.citation_check.invalid_indices == []


async def test_a_normal_run_is_untouched(logger, processed):
    result = await summarise(QUESTION, processed, FakeLLM([ANSWER]), logger)
    assert result.context_scale == 1.0
    assert not logger.events_of(E.CONTEXT_REDUCED)
    assert result.content_tokens_sent > 0


async def test_a_plain_llm_error_is_not_treated_as_an_oversized_prompt(logger, processed, monkeypatch):
    async def instant(_s):
        return None

    monkeypatch.setattr("asyncio.sleep", instant)
    with pytest.raises(LLMError):
        await summarise(QUESTION, processed, FakeLLM(error=LLMError("server on fire")), logger)
    assert not logger.events_of(E.CONTEXT_REDUCED)
