"""The logging system: schema, step uniqueness, concurrency and reports.

MOCKED — writes to a temporary directory, no network.
"""

from __future__ import annotations

import asyncio
import json

import pytest

from src.logging_system import events as E
from src.logging_system.logger import ExecutionLogger, excerpt, new_execution_id
from src.logging_system.reporter import read_jsonl, render_report, summarise


def test_every_event_carries_the_required_fields(logger):
    logger.log(E.RUN_STARTED, question="q")
    record = json.loads(logger.path.read_text().splitlines()[0])
    for field in E.REQUIRED_FIELDS:
        assert field in record
    assert record["execution_id"] == logger.execution_id
    assert "+" in record["timestamp"] or "Z" in record["timestamp"]   # timezone aware
    assert record["purpose"]                                          # plain-English reason


def test_unknown_event_names_are_rejected(logger):
    with pytest.raises(ValueError):
        logger.log("MADE_UP_EVENT")


def test_execution_ids_are_unique_and_sortable():
    ids = {new_execution_id() for _ in range(50)}
    assert len(ids) == 50
    assert all(i.startswith("run_") for i in ids)


def test_step_numbers_are_sequential_and_unique(logger):
    for _ in range(25):
        logger.log(E.PAGE_RETRIEVED, url="https://x")
    steps = [json.loads(line)["step"] for line in logger.path.read_text().splitlines()]
    assert steps == list(range(1, 26))


async def test_concurrent_logging_never_interleaves_or_reuses_a_step(tmp_path):
    """200 tasks logging at once: every line is valid JSON, every step unique."""
    log = ExecutionLogger(runs_dir=tmp_path / "runs")

    async def write(i: int) -> None:
        log.log(E.PAGE_RETRIEVED, url=f"https://example.com/{i}", content_length=i)

    await asyncio.gather(*(write(i) for i in range(200)))
    log.close()

    lines = log.path.read_text().splitlines()
    assert len(lines) == 200
    records = [json.loads(line) for line in lines]        # raises if any line is torn
    assert len({r["step"] for r in records}) == 200
    assert sorted(r["step"] for r in records) == list(range(1, 201))


def test_duration_is_recorded_when_supplied(logger):
    logger.log(E.SEARCH_COMPLETED, duration_ms=1234.5678, query="q")
    assert json.loads(logger.path.read_text())["duration_ms"] == 1234.57


def test_excerpt_is_bounded_and_marks_truncation():
    text = "x" * 5000
    out = excerpt(text)
    assert len(out) < 600
    assert "truncated" in out
    assert excerpt("") == ""


def test_report_renders_a_readable_trace(logger):
    logger.log(E.RUN_STARTED, question="What is columnar storage?")
    logger.log(E.SEARCH_COMPLETED, stage="searching", duration_ms=120.0,
               query="columnar storage", result_count=3)
    logger.log(E.LLM_CALL_COMPLETED, stage="summarising", prompt_tokens=100,
               completion_tokens=40, total_tokens=140, estimated_cost_usd=None)
    logger.log(E.RUN_COMPLETED, total_duration_ms=2500.0, final_answer="answer")
    logger.close()

    report = render_report(read_jsonl(logger.path))
    assert "EXECUTION REPORT" in report
    assert "What is columnar storage?" in report
    assert "COMPLETED" in report
    assert "140 total" in report
    assert "unavailable" in report              # cost, honestly reported
    assert "TIME PER STAGE" in report
    assert "[  2]" in report                    # numbered steps


def test_summarise_counts_what_happened(logger):
    logger.log(E.RUN_STARTED, question="q")
    logger.log(E.SEARCH_COMPLETED, query="q")
    logger.log(E.PAGE_RETRIEVED, url="https://a")
    logger.log(E.PAGE_RETRIEVAL_FAILED, url="https://b", status=E.STATUS_WARNING,
               reason="HTTP 403", fallback="search snippet")
    logger.log(E.DUPLICATE_DETECTED, url="https://a", status=E.STATUS_INFO)
    logger.log(E.RUN_COMPLETED, total_duration_ms=100.0)
    logger.close()

    stats = summarise(read_jsonl(logger.path))
    assert stats["status"] == "completed"
    assert (stats["searches"], stats["pages_retrieved"], stats["pages_failed"]) == (1, 1, 1)
    assert stats["duplicates"] == 1
    assert stats["total_tokens"] is None        # never invented when absent


def test_unreadable_log_line_is_reported_not_silently_dropped(tmp_path):
    path = tmp_path / "broken.jsonl"
    path.write_text('{"event":"RUN_STARTED","step":1,"status":"ok"}\n{not json}\n')
    records = read_jsonl(path)
    assert len(records) == 2
    assert "Unreadable log line 2" in records[1]["purpose"]


def test_closing_twice_is_safe(logger):
    logger.close()
    logger.close()


def test_stage_times_are_wall_clock_not_a_sum_of_concurrent_work(logger):
    """Five parallel searches taking 3s must not be reported as 10s."""
    logger.log(E.RUN_STARTED, question="q")
    for _ in range(5):
        logger.log(E.SEARCH_COMPLETED, stage="searching", duration_ms=2000.0, query="q")
    logger.log(E.RUN_COMPLETED, total_duration_ms=3100.0,
               stage_ms={"searching": 3000.0})
    logger.close()

    stats = summarise(read_jsonl(logger.path))
    assert stats["stage_ms"]["searching"] == 3000.0
    assert stats["stage_ms"]["searching"] <= stats["total_duration_ms"]


def test_fetch_retry_notices_do_not_inflate_the_failure_count(logger):
    """PAGE_RETRIEVAL_FAILED is emitted per retry as well as per degradation."""
    logger.log(E.RUN_STARTED, question="q")
    logger.log(E.PAGE_RETRIEVAL_FAILED, status=E.STATUS_WARNING, url="https://a",
               attempt=1, error="timeout")                      # a retry notice
    logger.log(E.PAGE_RETRIEVAL_FAILED, status=E.STATUS_WARNING, url="https://a",
               reason="timed out after 10s", fallback="search snippet")  # the real one
    logger.log(E.PAGE_RETRIEVED, url="https://b")
    logger.log(E.RUN_COMPLETED, total_duration_ms=1.0)
    logger.close()

    stats = summarise(read_jsonl(logger.path))
    assert stats["pages_failed"] == 1
    assert stats["fetch_retries"] == 1
