#!/usr/bin/env python3
"""Pre-recording readiness check.

    python check_ready.py

Confirms the agent can actually run right now: keys present, search provider
reachable, LLM provider reachable and inside its quota. Run this before
recording so a dead quota is never discovered on camera.
"""

from __future__ import annotations

import asyncio
import re
import sys

from src.config import Config


def _quota_hint(error: str) -> str:
    match = re.search(
        r"tokens per (day|minute) \(TP[DM]\): Limit (\d+), Used (\d+).*?try again in ([\dhms.]+)",
        error,
    )
    if match:
        window, limit, used, wait = match.groups()
        remaining = int(limit) - int(used)
        return (
            f"quota exhausted for this {window}: {used}/{limit} used "
            f"({remaining} left). Retry in {wait}."
        )
    return error[:150]


async def main() -> int:
    print("Research agent — readiness check\n" + "=" * 42)
    try:
        config = Config.load()
    except Exception as exc:
        print(f"✘ configuration invalid: {exc}")
        return 1

    ok = True

    # ---- keys
    missing = config.missing_keys()
    if missing:
        print(f"✘ missing keys: {', '.join(missing)}  → see .env")
        return 1
    print(f"✔ keys present     provider={config.active_provider} model={config.active_model}")
    print(f"✔ content budget   {config.effective_content_budget} tokens "
          f"(provider ceiling {config.provider_token_limit})")

    # ---- search
    from src.search import TavilyBackend

    try:
        results = await TavilyBackend(config.tavily_api_key).search("test query", 2)
        print(f"✔ search works     Tavily returned {len(results)} results")
    except Exception as exc:
        print(f"✘ search failed    {exc}")
        ok = False

    # ---- llm
    from src.llm import build_llm_client

    try:
        response = await build_llm_client(config).complete(
            system="Reply with OK.", user="ok", max_output_tokens=512
        )
        print(f"✔ LLM works        {response.model} responded in {response.latency_ms:.0f}ms")
    except Exception as exc:
        print(f"✘ LLM unavailable  {_quota_hint(str(exc))}")
        ok = False

    print("=" * 42)
    if ok:
        print("READY — a full run costs roughly 4,000-7,000 tokens.")
        print("If your daily quota is close to its limit, lower MAX_CONTENT_TOKENS")
        print("and MAX_SOURCES_TOTAL in .env to make each demo run cheaper.")
    else:
        print("NOT READY — fix the ✘ lines above before recording.")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
