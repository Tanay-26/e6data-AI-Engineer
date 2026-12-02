"""Citation verification. MOCKED — FakeLLM with scripted answers."""

from __future__ import annotations

import pytest

from src.logging_system import events as E
from src.processor import process_sources
from src.summarizer import render_sources_section, summarise, verify_citations
from tests.conftest import FakeLLM, make_fetched

QUESTION = "What are the differences between columnar and row-based storage engines?"


@pytest.fixture
def processed(logger):
    return process_sources(
        QUESTION,
        [
            make_fetched(url=f"https://src{i}.com/p", title=f"columnar row storage engines {i}",
                         content="columnar row based storage engines differences " * 60)
            for i in range(3)
        ],
        logger, max_content_tokens=20000,
    )


def test_every_marker_maps_to_a_retrieved_source(processed):
    check = verify_citations("A [1] and B [2].", processed)
    assert check.ok
    assert check.valid_indices == [1, 2]
    assert check.uncited_indices == [3]


def test_a_citation_to_a_source_that_was_never_retrieved_is_caught(processed):
    check = verify_citations("Claim [9].", processed)
    assert not check.ok
    assert check.invalid_indices == [9]


def test_answer_with_no_citations_is_detected(processed):
    check = verify_citations("No markers here at all.", processed)
    assert check.cited_indices == []
    assert check.uncited_indices == [1, 2, 3]


async def test_valid_citations_log_citation_verified(logger, processed):
    await summarise(QUESTION, processed, FakeLLM(["Finding [1] and [2]."]), logger)
    assert logger.events_of(E.CITATION_VERIFIED)
    assert not logger.events_of(E.CITATION_MISMATCH)


async def test_invalid_citation_logs_a_mismatch_and_surfaces_a_warning(logger, processed):
    result = await summarise(QUESTION, processed, FakeLLM(["Finding [1] and [7]."]), logger)
    mismatch = logger.events_of(E.CITATION_MISMATCH)[0]
    assert mismatch["invalid_citations"] == [7]
    assert mismatch["status"] == E.STATUS_WARNING
    assert result.citation_check.invalid_indices == [7]


def test_sources_section_lists_only_urls_actually_retrieved(processed):
    check = verify_citations("Uses [1].", processed)
    section = render_sources_section(processed, check)
    for item in processed:
        assert item.url in section
    assert "cited" in section
    assert "retrieved, not cited" in section


def test_sources_section_marks_snippet_only_sources(logger):
    processed = process_sources(
        QUESTION,
        [make_fetched(content="columnar row based storage engines differences " * 60,
                      status="snippet_fallback")],
        logger, max_content_tokens=5000,
    )
    section = render_sources_section(processed, verify_citations("[1]", processed))
    assert "search snippet only" in section
