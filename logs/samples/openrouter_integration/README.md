# OpenRouter integration — live evidence

Unedited logs from real runs against the live OpenRouter API on 2026-12-02.
Preserved here because `logs/runs/` is gitignored and gets cleared between
sessions. **Do not modify or regenerate these files** — they are the record.

| Log | What it proves |
|---|---|
| `run_20261202_113559_30928103` | **OpenRouter works end to end.** A full research run served by `nvidia/nemotron-3.5-super-vl:free`: all seven required sections, 6 sources, 6 citations verified, `answer_truncated=false`, `missing_sections=[]`. |
| `run_20261202_113701_f0ef979d` | **Fallback works, live.** The primary (`openrouter`, pointed at the rate-limited `google/gemma-4-31b-it:free`) returned HTTP 429, so the agent switched to Groq and the run still completed with 6 sources and no citation warnings. Look for the `PROVIDER_FALLBACK` event naming both providers and the reason. |
| `run_20261202_113733_3cf5b676` | **A bad key fails loudly and never leaks.** With a deliberately invalid `OPENROUTER_API_KEY`, the run ends as `LLMAuthError`, **zero** `PROVIDER_FALLBACK` events — a rejected key is a configuration problem, not a temporary outage, so the agent must not hide it behind another provider — and the key itself appears nowhere in the log. |
| `run_20261202_113339_3657660b` | **The truncation bug, before the fix.** This run reported `status=completed` while its answer stopped mid-sentence at exactly 4,096 completion tokens, missing *Comparisons*, *Conflicting information* and *Conclusion*. Citation verification passed, because it only checks that the `[n]` markers present are valid — not that the answer is finished. Compare with `…30928103` above, which is the same question after the fix. |

## Reading them

```bash
python view_logs.py --runs-dir logs/samples/openrouter_integration
python view_logs.py --runs-dir logs/samples/openrouter_integration run_20261202_113701_f0ef979d
```

The second command is the clearest demonstration: search the output for
`PROVIDER_FALLBACK` to see the provider switch, its reason, and both models.

## A note on what is in here

These logs contain the research questions, the URLs retrieved, bounded
500-character excerpts of page text, token counts and timings. They contain no
API keys: `redact()` runs on every event before it is written, and all four
files were scanned for key-shaped values before being committed. See
[PRIVACY.md](../../../PRIVACY.md).
