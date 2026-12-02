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
    if config.fallback_providers:
        print(f"✔ fallback chain   {' → '.join([config.active_provider] + config.fallback_providers)}")
    else:
        print("! fallback chain   none — only one LLM provider has a key")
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
        print(f"✔ LLM reachable    {response.model} responded in {response.latency_ms:.0f}ms")
    except Exception as exc:
        print(f"✘ LLM unavailable  {_quota_hint(str(exc))}")
        ok = False

    if ok and config.active_provider == "groq":
        await _groq_quota(config)

    print("=" * 42)
    if ok:
        print("Reachable — but note the limit this CANNOT see.")
        print()
        print("A full research run costs roughly 4,000-7,000 tokens. The")
        print("per-minute budget is shown above; the provider does NOT publish the")
        print("remaining DAILY budget — it is reported only when a request is refused.")
        print()
        print("So the real check is a full run: start the app and research one")
        print("question. If that succeeds, you are ready to record. If it fails on")
        print("the daily budget, wait for the window to roll, or lower")
        print("MAX_SOURCES_TOTAL and MAX_CONTENT_TOKENS in .env.")
    else:
        print("NOT READY — fix the ✘ lines above before recording.")
    return 0 if ok else 1


async def _groq_quota(config: Config) -> None:
    """Print Groq's published per-minute quota headers."""
    try:
        from groq import AsyncGroq

        client = AsyncGroq(api_key=config.groq_api_key, max_retries=0)
        raw = await client.chat.completions.with_raw_response.create(
            model=config.groq_model,
            messages=[{"role": "user", "content": "ok"}],
            max_tokens=16,
        )
        headers = raw.headers
        remaining = headers.get("x-ratelimit-remaining-tokens")
        limit = headers.get("x-ratelimit-limit-tokens")
        if remaining and limit:
            mark = "✔" if int(remaining) / max(1, int(limit)) > 0.6 else "!"
            print(f"{mark} per-minute quota {remaining}/{limit} tokens left "
                  f"(resets in {headers.get('x-ratelimit-reset-tokens', '?')})")
        left = headers.get("x-ratelimit-remaining-requests")
        if left:
            print(f"✔ requests left    {left}/"
                  f"{headers.get('x-ratelimit-limit-requests', '?')} today "
                  f"(resets in {headers.get('x-ratelimit-reset-requests', '?')})")
    except Exception:
        return


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
