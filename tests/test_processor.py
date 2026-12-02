"""Relevance scoring, token budgeting and content selection. MOCKED — pure functions."""

from __future__ import annotations

from src.logging_system import events as E
from src.processor import MIN_RELEVANCE, build_source_block, process_sources, relevance_score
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


def test_budget_exhaustion_drops_later_sources_with_a_reason(logger):
    sources = [
        make_fetched(url=f"https://s{i}.com", title="columnar row storage engines",
                     content="columnar row based storage engines differences " * 500)
        for i in range(4)
    ]
    kept = process_sources(QUESTION, sources, logger, max_content_tokens=900)
    assert len(kept) < len(sources)
    assert any("token budget" in e["reason"] for e in logger.events_of(E.SOURCE_REJECTED))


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
