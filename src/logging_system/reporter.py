"""Turn a run's JSONL into a report a non-engineer can read.

The goal from the brief is literal: "a log a stranger could follow". The report
numbers every step, says in plain English why it happened, shows the exact
input and a bounded output, and aligns timings so the expensive steps stand out.
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable

from . import events as E

_SEPARATOR = "-" * 78


def read_jsonl(path: Path | str) -> list[dict[str, Any]]:
    """Load a run's events. Malformed lines are reported, never silently dropped."""
    records: list[dict[str, Any]] = []
    with Path(path).open(encoding="utf-8") as handle:
        for number, line in enumerate(handle, start=1):
            line = line.strip()
            if not line:
                continue
            try:
                records.append(json.loads(line))
            except json.JSONDecodeError as exc:
                records.append(
                    {
                        "event": "RUN_FAILED",
                        "step": number,
                        "status": "failed",
                        "purpose": f"Unreadable log line {number}: {exc}",
                        "execution_id": "unknown",
                        "timestamp": "unknown",
                    }
                )
    return records


def _fmt_ms(ms: float | None) -> str:
    if ms is None:
        return "    —    "
    if ms >= 1000:
        return f"{ms / 1000:7.2f}s "
    return f"{ms:7.0f}ms"


def _fmt_time(iso: str) -> str:
    try:
        return datetime.fromisoformat(iso).strftime("%H:%M:%S.%f")[:-3]
    except (ValueError, TypeError):
        return str(iso)


def _detail_lines(record: dict[str, Any]) -> list[str]:
    """Render the event-specific fields, one indented ``key: value`` per line."""
    skip = {"execution_id", "timestamp", "event", "step", "status", "purpose",
            "duration_ms", "stage"}
    lines: list[str] = []
    for key, value in record.items():
        if key in skip:
            continue
        if isinstance(value, (dict, list)):
            rendered = json.dumps(value, ensure_ascii=False, indent=2, default=str)
            first, *rest = rendered.splitlines()
            lines.append(f"        {key}: {first}")
            lines.extend(f"        {' ' * (len(key) + 2)}{r}" for r in rest)
        else:
            text = str(value)
            if "\n" in text:
                lines.append(f"        {key}:")
                lines.extend(f"          | {t}" for t in text.splitlines())
            else:
                lines.append(f"        {key}: {text}")
    return lines


def summarise(records: Iterable[dict[str, Any]]) -> dict[str, Any]:
    """Headline numbers for a run, computed from its events."""
    records = list(records)
    by_event: dict[str, list[dict[str, Any]]] = {}
    for record in records:
        by_event.setdefault(record.get("event", "?"), []).append(record)

    started = by_event.get(E.RUN_STARTED, [{}])[0]
    finished = (by_event.get(E.RUN_COMPLETED) or by_event.get(E.RUN_FAILED) or [{}])[0]
    llm_calls = by_event.get(E.LLM_CALL_COMPLETED, [])

    prompt_tokens = sum(c.get("prompt_tokens") or 0 for c in llm_calls)
    completion_tokens = sum(c.get("completion_tokens") or 0 for c in llm_calls)
    usage_known = any(c.get("prompt_tokens") is not None for c in llm_calls)
    costs = [c.get("estimated_cost_usd") for c in llm_calls]
    known_costs = [c for c in costs if isinstance(c, (int, float))]

    # Per-stage wall-clock time, as measured by the orchestrator. Summing the
    # duration of individual events would double-count work that ran
    # concurrently: five parallel searches taking 3s of wall clock would be
    # reported as 10s, which is not what a reader means by "how long did
    # searching take".
    stage_ms: dict[str, float] = dict(finished.get("stage_ms") or {})
    if not stage_ms:
        for record in records:
            stage = record.get("stage")
            if stage and record.get("duration_ms") is not None:
                stage_ms[stage] = stage_ms.get(stage, 0.0) + float(record["duration_ms"])

    return {
        "execution_id": started.get("execution_id") or (records[0].get("execution_id") if records else "unknown"),
        "question": started.get("question") or by_event.get(E.INPUT_RECEIVED, [{}])[0].get("question", ""),
        "started_at": started.get("timestamp", "unknown"),
        "ended_at": finished.get("timestamp", "unknown"),
        "status": "completed" if by_event.get(E.RUN_COMPLETED) else (
            "failed" if by_event.get(E.RUN_FAILED) else "incomplete"
        ),
        "total_duration_ms": finished.get("total_duration_ms"),
        "event_count": len(records),
        "searches": len(by_event.get(E.SEARCH_COMPLETED, [])),
        "pages_retrieved": len(by_event.get(E.PAGE_RETRIEVED, [])),
        # Only count pages that actually ended up degraded. The same event is
        # also emitted for each retry attempt, and counting those would report
        # more failures than there were pages.
        "pages_failed": len(
            [e for e in by_event.get(E.PAGE_RETRIEVAL_FAILED, []) if e.get("fallback")]
        ),
        "fetch_retries": len(
            [e for e in by_event.get(E.PAGE_RETRIEVAL_FAILED, []) if not e.get("fallback")]
        ),
        "duplicates": len(by_event.get(E.DUPLICATE_DETECTED, [])),
        "sources_rejected": len(by_event.get(E.SOURCE_REJECTED, [])),
        "llm_calls": len(llm_calls),
        "llm_failures": len(by_event.get(E.LLM_CALL_FAILED, [])),
        "citation_mismatches": len(by_event.get(E.CITATION_MISMATCH, [])),
        "prompt_tokens": prompt_tokens if usage_known else None,
        "completion_tokens": completion_tokens if usage_known else None,
        "total_tokens": (prompt_tokens + completion_tokens) if usage_known else None,
        "estimated_cost_usd": round(sum(known_costs), 6) if known_costs else None,
        "stage_ms": stage_ms,
        "error": finished.get("error") or finished.get("error_message"),
    }


def render_report(records: Iterable[dict[str, Any]]) -> str:
    """Render the full human-readable report for one run."""
    records = sorted(list(records), key=lambda r: r.get("step", 0))
    stats = summarise(records)

    out: list[str] = []
    out.append("=" * 78)
    out.append("RESEARCH AGENT — EXECUTION REPORT")
    out.append("=" * 78)
    out.append("")
    out.append(f"Execution ID : {stats['execution_id']}")
    out.append(f"Question     : {stats['question'] or '(none recorded)'}")
    out.append(f"Started      : {stats['started_at']}")
    out.append(f"Ended        : {stats['ended_at']}")
    out.append(f"Status       : {stats['status'].upper()}")
    total = stats["total_duration_ms"]
    out.append(f"Duration     : {_fmt_ms(total).strip() if total is not None else 'unavailable'}")
    tokens = stats["total_tokens"]
    if tokens is None:
        out.append("Tokens       : unavailable (the provider did not report usage)")
    else:
        out.append(
            f"Tokens       : {tokens} total "
            f"({stats['prompt_tokens']} in / {stats['completion_tokens']} out)"
        )
    cost = stats["estimated_cost_usd"]
    out.append(
        f"Est. cost    : ${cost:.6f}" if cost is not None
        else "Est. cost    : unavailable (no published price recorded for this model)"
    )
    out.append(
        f"Retrieval    : {stats['searches']} searches, "
        f"{stats['pages_retrieved']} pages read, {stats['pages_failed']} degraded to snippet, "
        f"{stats['duplicates']} duplicates skipped, {stats['sources_rejected']} sources rejected"
    )
    if stats["error"]:
        out.append(f"Error        : {stats['error']}")
    out.append("")

    if stats["stage_ms"]:
        out.append("TIME PER STAGE")
        out.append(_SEPARATOR)
        for stage in E.STAGES:
            if stage in stats["stage_ms"]:
                out.append(f"  {stage:<14} {_fmt_ms(stats['stage_ms'][stage])}")
        out.append("")

    out.append("STEP-BY-STEP TRACE")
    out.append(_SEPARATOR)
    for record in records:
        step = record.get("step", 0)
        event = record.get("event", "?")
        status = record.get("status", "")
        marker = {"ok": "✔", "failed": "✘", "warning": "!", "info": "·"}.get(status, "·")
        out.append(
            f"  [{step:>3}] {marker} {_fmt_time(record.get('timestamp', ''))}  "
            f"{event:<24} {_fmt_ms(record.get('duration_ms'))}"
        )
        purpose = record.get("purpose")
        if purpose:
            out.append(f"        why: {purpose}")
        out.extend(_detail_lines(record))
        out.append("")

    out.append(_SEPARATOR)
    out.append("End of report.")
    return "\n".join(out)


def write_report(jsonl_path: Path | str, report_path: Path | str | None = None) -> Path:
    """Render ``jsonl_path`` to a ``.md`` report next to it and return its path."""
    jsonl_path = Path(jsonl_path)
    report_path = Path(report_path) if report_path else jsonl_path.with_suffix(".md")
    report_path.write_text(render_report(read_jsonl(jsonl_path)), encoding="utf-8")
    return report_path
