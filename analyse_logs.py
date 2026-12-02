#!/usr/bin/env python3
"""Aggregate statistics across a set of execution logs.

    python analyse_logs.py --csv logs/phase2_batch.csv

Reads only the runs listed in the batch CSV, so development runs are never
mixed into the Phase 2 numbers. Everything printed is computed from the logs.
"""

from __future__ import annotations

import argparse
import csv
import json
import statistics
from collections import Counter, defaultdict
from pathlib import Path

from src.logging_system import events as E
from src.logging_system.reporter import read_jsonl, summarise


def percentile(values: list[float], pct: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    index = min(len(ordered) - 1, int(round((pct / 100) * (len(ordered) - 1))))
    return ordered[index]


def load(csv_path: Path, runs_dir: Path) -> list[tuple[dict, list[dict]]]:
    rows: list[tuple[dict, list[dict]]] = []
    with csv_path.open(encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            path = runs_dir / f"{row['execution_id']}.jsonl"
            if path.exists():
                rows.append((row, read_jsonl(path)))
    return rows


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--csv", type=Path, default=Path("logs/phase2_batch.csv"))
    parser.add_argument("--runs-dir", type=Path, default=Path("logs/runs"))
    args = parser.parse_args(argv)

    data = load(args.csv, args.runs_dir)
    if not data:
        print("No runs found. Has the batch finished?")
        return 1

    n = len(data)
    stats = [summarise(records) for _, records in data]
    ok = [s for s in stats if s["status"] == "completed"]

    print(f"RUNS ANALYSED: {n}")
    print(f"Succeeded    : {len(ok)} ({len(ok) / n:.0%})")
    print(f"Failed       : {n - len(ok)}")
    print()

    # ---- durations -------------------------------------------------------
    durations = [s["total_duration_ms"] / 1000 for s in stats if s["total_duration_ms"]]
    print("DURATION (s)")
    print(f"  mean {statistics.mean(durations):6.2f}   median {statistics.median(durations):6.2f}"
          f"   p95 {percentile(durations, 95):6.2f}   max {max(durations):6.2f}")
    print()

    # ---- per-stage -------------------------------------------------------
    stage_values: dict[str, list[float]] = defaultdict(list)
    for s in stats:
        for stage, ms in (s["stage_ms"] or {}).items():
            stage_values[stage].append(ms / 1000)
    print(f"{'STAGE':<14}{'mean s':>9}{'p95 s':>9}{'max s':>9}{'% of total':>12}")
    total_mean = sum(statistics.mean(v) for v in stage_values.values()) or 1
    for stage in E.STAGES:
        values = stage_values.get(stage)
        if not values:
            continue
        mean = statistics.mean(values)
        print(f"{stage:<14}{mean:>9.2f}{percentile(values, 95):>9.2f}"
              f"{max(values):>9.2f}{mean / total_mean:>11.0%}")
    print()

    # ---- retrieval -------------------------------------------------------
    print("RETRIEVAL PER RUN (mean)")
    for field, label in [("searches", "searches"), ("pages_retrieved", "pages read"),
                         ("pages_failed", "degraded to snippet"),
                         ("duplicates", "duplicates skipped"),
                         ("sources_rejected", "sources rejected")]:
        values = [s[field] for s in stats]
        print(f"  {label:<22}{statistics.mean(values):6.2f}   (total {sum(values)})")
    sources_used = [int(row["sources_retrieved"]) for row, _ in data]
    print(f"  {'sources cited':<22}{statistics.mean(sources_used):6.2f}   (total {sum(sources_used)})")
    print()

    # ---- tokens ----------------------------------------------------------
    tokens = [s["total_tokens"] for s in stats if s["total_tokens"]]
    if tokens:
        print("TOKENS PER RUN")
        print(f"  mean {statistics.mean(tokens):8.0f}   p95 {percentile(tokens, 95):8.0f}"
              f"   max {max(tokens):8.0f}   total {sum(tokens)}")
    costs = [s["estimated_cost_usd"] for s in stats if s["estimated_cost_usd"] is not None]
    print(f"  estimated cost: {'unavailable - no verified published price for this model' if not costs else sum(costs)}")
    print()

    # ---- failures --------------------------------------------------------
    failures = Counter(row["error_type"] for row, _ in data if row["status"] == "failed")
    print("FAILURE TAXONOMY")
    if failures:
        for name, count in failures.most_common():
            print(f"  {name:<28}{count}")
    else:
        print("  (none)")
    print()

    # ---- fetch failure reasons ------------------------------------------
    reasons = Counter()
    for _, records in data:
        for r in records:
            if r["event"] == E.PAGE_RETRIEVAL_FAILED and r.get("fallback"):
                reason = r.get("reason", "")
                key = (
                    "HTTP 403" if "403" in reason else
                    "HTTP 404" if "404" in reason else
                    f"HTTP {reason.split()[1]}" if reason.startswith("HTTP ") else
                    "timeout" if "timed out" in reason else
                    "DNS / connection" if "ConnectError" in reason or "nodename" in reason else
                    "non-HTML content" if "content type" in reason else
                    "empty extraction" if "extraction produced" in reason else
                    reason[:40]
                )
                reasons[key] += 1
    print("WHY PAGES COULD NOT BE READ")
    for name, count in reasons.most_common():
        print(f"  {name:<28}{count}")
    print()

    # ---- citation health -------------------------------------------------
    mismatches = sum(s["citation_mismatches"] for s in stats)
    uncited = 0
    for _, records in data:
        for r in records:
            if r["event"] == E.CITATION_VERIFIED:
                uncited += len(r.get("retrieved_but_uncited") or [])
    print("CITATIONS")
    print(f"  runs with a mismatch      {mismatches}")
    print(f"  retrieved but never cited {uncited}")
    print()

    # ---- repeated searches across runs ----------------------------------
    queries = Counter()
    urls = Counter()
    for _, records in data:
        for r in records:
            if r["event"] == E.SEARCH_COMPLETED:
                queries[r["query"].lower()] += 1
                for u in r.get("urls") or []:
                    urls[u] += 1
    repeat_q = {q: c for q, c in queries.items() if c > 1}
    print("REPEATED WORK ACROSS RUNS")
    print(f"  distinct search queries   {len(queries)} (total {sum(queries.values())})")
    print(f"  queries issued more than once: {len(repeat_q)}")
    for q, c in sorted(repeat_q.items(), key=lambda kv: -kv[1])[:5]:
        print(f"    {c}x  {q[:62]}")
    repeat_u = {u: c for u, c in urls.items() if c > 1}
    print(f"  distinct URLs seen        {len(urls)} (total {sum(urls.values())})")
    print(f"  URLs returned more than once: {len(repeat_u)}")
    print()

    # ---- plan origin -----------------------------------------------------
    origins = Counter()
    for _, records in data:
        for r in records:
            if r["event"] == E.PLAN_CREATED:
                origins[r["plan"].get("origin", "?")] += 1
    print("PLAN ORIGIN")
    for name, count in origins.most_common():
        print(f"  {name:<28}{count}")
    print()

    # ---- per-run table ---------------------------------------------------
    print(f"{'ID':<5}{'CATEGORY':<28}{'STATUS':<10}{'SRC':>4}{'DUR':>7}{'TOKENS':>8}  ERROR")
    for row, records in data:
        s = summarise(records)
        dur = s["total_duration_ms"] / 1000 if s["total_duration_ms"] else 0
        print(f"{row['test_id']:<5}{row['category'][:27]:<28}{row['status']:<10}"
              f"{row['sources_retrieved']:>4}{dur:>7.1f}"
              f"{(str(s['total_tokens']) if s['total_tokens'] else '-'):>8}  {row['error_type']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
