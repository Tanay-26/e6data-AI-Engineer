#!/usr/bin/env python3
"""Run a file of questions through the real pipeline, headlessly.

    python run_batch.py questions.txt
    python run_batch.py questions.txt --out logs/batch_results.csv --delay 3

Used in Phase 2 to generate the logs that the analysis reads. Every run goes
through the same ``ResearchAgent`` the UI uses — nothing here is mocked.
"""

from __future__ import annotations

import argparse
import csv
import time
from pathlib import Path

from src.agent import ResearchAgent
from src.config import Config

FIELDS = [
    "test_id", "question", "category", "status", "execution_id",
    "sources_retrieved", "pages_fetched", "duration_s",
    "prompt_tokens", "completion_tokens", "estimated_cost_usd",
    "citation_warnings", "error_type", "error",
]


def read_questions(path: Path) -> list[tuple[str, str]]:
    """Read ``category | question`` lines, skipping blanks and ``#`` comments."""
    items: list[tuple[str, str]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        category, _, question = line.partition("|")
        if question:
            items.append((category.strip(), question.strip()))
        else:
            items.append(("uncategorised", category.strip()))
    return items


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("questions", type=Path, help="file of 'category | question' lines")
    parser.add_argument("--out", type=Path, default=Path("logs/batch_results.csv"))
    parser.add_argument("--delay", type=float, default=2.0, help="seconds between runs (be kind to free tiers)")
    parser.add_argument("--start", type=int, default=1, help="first test number to run")
    args = parser.parse_args(argv)

    config = Config.load()
    config.require_runnable()
    agent = ResearchAgent(config)

    items = read_questions(args.questions)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    existing = args.out.exists()
    with args.out.open("a", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=FIELDS)
        if not existing:
            writer.writeheader()
        for number, (category, question) in enumerate(items, start=1):
            if number < args.start:
                continue
            test_id = f"T{number:02d}"
            print(f"[{test_id}] ({category}) {question[:70]}")
            result = agent.run_sync(question)
            writer.writerow(
                {
                    "test_id": test_id,
                    "question": question,
                    "category": category,
                    "status": result.status,
                    "execution_id": result.execution_id,
                    "sources_retrieved": len(result.sources),
                    "pages_fetched": sum(1 for f in result.fetched if f.status == "fetched"),
                    "duration_s": round(result.duration_ms / 1000, 2),
                    "prompt_tokens": result.prompt_tokens if result.prompt_tokens is not None else "unavailable",
                    "completion_tokens": result.completion_tokens if result.completion_tokens is not None else "unavailable",
                    "estimated_cost_usd": result.estimated_cost_usd if result.estimated_cost_usd is not None else "unavailable",
                    "citation_warnings": ";".join(map(str, result.citation_warnings)),
                    "error_type": result.error_type,
                    "error": result.error[:200],
                }
            )
            handle.flush()
            print(
                f"      -> {result.status} in {result.duration_ms / 1000:.1f}s, "
                f"{len(result.sources)} sources, log {result.execution_id}"
            )
            if number < len(items):
                time.sleep(args.delay)
    print(f"\nWrote {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
