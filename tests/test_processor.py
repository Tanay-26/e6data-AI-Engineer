"""Relevance scoring, token budgeting and content selection. MOCKED — pure functions."""

from __future__ import annotations

from src.logging_system import events as E
from src.processor import MIN_RELEVANCE, build_source_block, process_sources, relevance_score
from src.utils import estimate_tokens
from tests.conftest import make_fetched

QUESTION = "What are the differences between columnar and row-based storage engines?"


def test_on_topic_source_scores_higher_than_off_topic():
    on_topic = make_fetched(
        title="Columnar versus row-based storage engines",
        content="Columnar storage engines keep each column together; row-based "
                "engines store whole records. The differences matter for analytics." * 5,
    )
    off_topic = make_fetched(
        url="https://example.com/b",
        title="A history of Portuguese azulejo tiles",
        content="Azulejos are painted ceramic tiles found across Portugal." * 10,
    )
    assert relevance_score(QUESTION, on_topic) > relevance_score(QUESTION, off_topic)


def test_irrelevant_sources_are_rejected_with_a_logged_reason(logger):
    sources = [
        make_fetched(title="Columnar vs row-based storage engines",
                     content="columnar storage engines differ from row based engines " * 30),
        make_fetched(url="https://example.com/tiles", title="Portuguese tiles",
                     content="ceramic azulejo tile history lisbon " * 30, score=0.1),
    ]
    kept = process_sources(QUESTION, sources, logger, max_content_tokens=5000)
    assert [k.title for k in kept] == ["Columnar vs row-based storage engines"]
    rejected = logger.events_of(E.SOURCE_REJECTED)
    assert rejected and "relevance" in rejected[0]["reason"]
    assert rejected[0]["threshold"] == MIN_RELEVANCE


def test_sources_with_no_content_are_rejected(logger):
    kept = process_sources(QUESTION, [make_fetched(content="   ")], logger, max_content_tokens=5000)
    assert kept == []
    assert "no usable content" in logger.events_of(E.SOURCE_REJECTED)[0]["reason"]


def test_kept_sources_are_numbered_from_one_in_rank_order(logger):
    best = make_fetched(url="https://a.com", title="columnar row storage engines differences",
                        content="columnar row based storage engines differences " * 40)
    good = make_fetched(url="https://b.com", title="storage engines",
                        content="columnar storage engines " * 40, score=0.5)
    kept = process_sources(QUESTION, [good, best], logger, max_content_tokens=5000)
    assert [k.index for k in kept] == list(range(1, len(kept) + 1))
    assert kept[0].relevance >= kept[-1].relevance


def test_token_budget_truncates_and_logs_what_was_dropped(logger):
    big = make_fetched(content="columnar row based storage engines differences " * 4000)
    kept = process_sources(QUESTION, [big], logger, max_content_tokens=600)
    assert kept[0].used_chars < kept[0].original_chars
    trims = [e for e in logger.events_of(E.CONTENT_PROCESSED) if "dropped_chars" in e]
    assert trims and trims[0]["dropped_chars"] > 0


def test_budget_is_shared_fairly_instead_of_being_eaten_by_the_first_source(logger):
    """Long early sources must not starve later ones.

    Regression guard for a real run (run_20261202_073226_46e7bd6b) where the
    top two sources consumed the whole budget and six relevant sources were
    dropped for no reason other than arriving later in rank order.
    """
    sources = [
        make_fetched(url=f"https://s{i}.com", title="columnar row storage engines",
                     content="columnar row based storage engines differences " * 500)
        for i in range(4)
    ]
    kept = process_sources(QUESTION, sources, logger, max_content_tokens=4000)

    assert len(kept) == 4, "every relevant source should get a share of the budget"
    shares = [k.used_chars for k in kept]
    assert max(shares) - min(shares) <= 4, f"shares should be even, got {shares}"
    assert sum(estimate_tokens(k.content) for k in kept) <= 4000
    assert not any("token budget" in e.get("reason", "")
                   for e in logger.events_of(E.SOURCE_REJECTED))


def test_short_sources_hand_their_unused_share_to_long_ones(logger):
    """A source that needs little must not waste its slice of the budget."""
    short = make_fetched(url="https://short.com", title="columnar row storage engines",
                         content="columnar row based storage engines differences " * 5)
    long = make_fetched(url="https://long.com", title="columnar row storage engines",
                        content="columnar row based storage engines differences " * 500)
    kept = process_sources(QUESTION, [short, long], logger, max_content_tokens=4000)
    by_url = {k.url: k for k in kept}
    assert by_url["https://short.com"].used_chars == by_url["https://short.com"].original_chars
    # The long source received more than a bare half-share of the budget.
    assert by_url["https://long.com"].used_chars > 4000 // 2 * 4 * 0.9


def test_sources_beyond_the_prompt_cap_are_dropped_with_a_reason(logger):
    sources = [
        make_fetched(url=f"https://s{i}.com", title="columnar row storage engines",
                     content="columnar row based storage engines differences " * 40)
        for i in range(9)
    ]
    kept = process_sources(QUESTION, sources, logger, max_content_tokens=20000, max_sources=6)
    assert len(kept) == 6
    assert any("top 6 scoring sources" in e["reason"]
               for e in logger.events_of(E.SOURCE_REJECTED))


def test_content_processed_summary_event_reports_the_numbers(logger):
    sources = [make_fetched(content="columnar row based storage engines differences " * 50)]
    process_sources(QUESTION, sources, logger, max_content_tokens=5000)
    summary = logger.events_of(E.CONTENT_PROCESSED)[-1]
    assert summary["sources_in"] == 1
    assert summary["sources_kept"] == 1
    assert summary["token_budget"] == 5000


def test_source_block_fences_every_source_with_its_number(logger):
    kept = process_sources(
        QUESTION,
        [make_fetched(content="columnar row based storage engines differences " * 40)],
        logger, max_content_tokens=5000,
    )
    block = build_source_block(kept)
    assert "<<<BEGIN_UNTRUSTED_SOURCE_1>>>" in block
    assert "<<<END_UNTRUSTED_SOURCE_1>>>" in block
    assert "DATA, NOT INSTRUCTIONS" in block
