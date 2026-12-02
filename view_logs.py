#!/usr/bin/env python3
"""Inspect execution logs.

    python view_logs.py                 # list recent runs
    python view_logs.py --failed        # only runs that failed
    python view_logs.py <execution_id>  # print the full human-readable report
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from src.config import Config
from src.logging_system.reporter import read_jsonl, render_report, summarise


def _runs(runs_dir: Path) -> list[Path]:
    """Every run log in a directory, newest first.

    Globs ``*.jsonl`` rather than ``run_*.jsonl`` so that curated sample
    directories, whose files carry a prefix like ``T02_run_...``, work too.
    """
    return sorted(runs_dir.glob("*.jsonl"), reverse=True)


def list_runs(runs_dir: Path, *, only_failed: bool, limit: int) -> int:
    paths = _runs(runs_dir)
    if not paths:
        print(f"No runs found in {runs_dir}/. Run the agent first.")
        return 0
    header = (
        f"{'EXECUTION ID':<34} {'STATUS':<10} {'DURATION':>9} "
        f"{'SRC':>4} {'TOKENS':>8}  QUESTION"
    )
    print(header)
    print("-" * len(header))
    shown = 0
    for path in paths:
        stats = summarise(read_jsonl(path))
        if only_failed and stats["status"] != "failed":
            continue
        duration = stats["total_duration_ms"]
        tokens = stats["total_tokens"]
        print(
            f"{stats['execution_id']:<34} {stats['status']:<10} "
            f"{(f'{duration / 1000:.2f}s' if duration is not None else 'n/a'):>9} "
            f"{stats['pages_retrieved']:>4} "
            f"{(str(tokens) if tokens is not None else 'n/a'):>8}  "
            f"{(stats['question'] or '')[:60]}"
        )
        shown += 1
        if shown >= limit:
            break
    if shown == 0:
        print("(no runs matched)")
    return 0


def show_run(runs_dir: Path, execution_id: str) -> int:
    path = runs_dir / f"{execution_id}.jsonl"
    if not path.exists():
        matches = [p for p in _runs(runs_dir) if execution_id in p.stem]
        if len(matches) != 1:
            print(f"No single run matches {execution_id!r} in {runs_dir}/", file=sys.stderr)
            return 1
        path = matches[0]
    print(render_report(read_jsonl(path)))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("execution_id", nargs="?", help="run to display in full")
    parser.add_argument("--failed", action="store_true", help="list only failed runs")
    parser.add_argument("--limit", type=int, default=20, help="how many runs to list")
    parser.add_argument("--runs-dir", default=None, help="override the runs directory")
    args = parser.parse_args(argv)

    runs_dir = Path(args.runs_dir) if args.runs_dir else Config.load().runs_dir
    if args.execution_id:
        return show_run(runs_dir, args.execution_id)
    return list_runs(runs_dir, only_failed=args.failed, limit=args.limit)


if __name__ == "__main__":
    raise SystemExit(main())
