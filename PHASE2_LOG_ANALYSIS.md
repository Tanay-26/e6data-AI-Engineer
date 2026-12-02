# Phase 2 — Log analysis

25 questions, 25 real runs against live Tavily + Groq, no mocking.
Inputs: `questions.txt` · Results: `PHASE2_TEST_RESULTS.md`, `logs/phase2_batch.csv`
Raw logs: `logs/runs/` · Reproduce with `python analyse_logs.py --csv logs/phase2_batch.csv`

Every number below is computed from the logs by `analyse_logs.py`. Nothing is
estimated by hand.

---

## 1. Headline

| Metric | Value |
|---|---|
| Runs | 25 |
| Succeeded | 19 (**76%**) |
| Failed | 6 (24%) |
| Mean duration | 12.05s |
| Median / p95 / max | 12.31s / 16.83s / 17.05s |
| Mean tokens per run | 5,682 (p95 8,189, max 8,847) |
| Total tokens | 142,060 |
| Estimated cost | `unavailable` — no verified published price for `openai/gpt-oss-120b` |

## 2. Where the time goes

| Stage | mean | p95 | max | share |
|---|---|---|---|---|
| planning | 1.74s | 2.18s | 2.37s | 14% |
| searching | 3.13s | 5.38s | 7.03s | 24% |
| fetching | 3.68s | 6.71s | 8.42s | 29% |
| analysing | 0.02s | 0.04s | 0.04s | 0% |
| **summarising** | **4.26s** | **6.37s** | **6.55s** | **33%** |
| verifying | 0.00s | 0.00s | 0.00s | 0% |

```
summarising  ████████████████████████████████  33%
fetching     █████████████████████████████     29%
searching    ████████████████████████          24%
planning     ██████████████                    14%
analysing/verifying                             <1%
```

The two LLM calls together are 47% of wall-clock time; retrieval (search +
fetch) is 53%. Scoring and citation verification are free — both run in
single-digit milliseconds, which settles any question of whether verification
is worth its cost.

## 3. Failures — every one is a token limit

| Error | Count | Runs | Real provider message |
|---|---|---|---|
| `RateLimitError` | 4 | T21–T24 | `429 ... tokens per day (TPD): Limit 200000, Used 199153` |
| `ContextTooLargeError` | 2 | T07, T10 | `413 ... tokens per minute (TPM): Limit 8000, Requested 8100` |

**100% of failures were provider token-limit errors.** Not one failure came
from retrieval, parsing, extraction, citation handling or a crash. The pipeline
itself did not break once in 25 runs; what broke was the agent's relationship
with its provider's quota.

The four TPD failures are the free tier's **daily** budget running out after
~200,000 tokens — the last four runs of the batch. No code change fixes that;
it is a budget fact, and it is why the mean-token figure matters.

The two TPM failures are different and actionable: both reached synthesis with
the content budget fully spent at **4,998 of 5,000 tokens**.

## 4. The budget never had any headroom

Content tokens per run, measured at `CONTENT_PROCESSED`:

```
mean 4,823    max 4,998    runs at or above 4,800: 24 of 25
```

The budget was not a *limit* the agent occasionally approached — it was a
target it hit on almost every run. 24 of 25 runs pushed the content to within
4% of the cap, so any run whose prompt overhead or output ran slightly long
crossed the provider's 8,000-token ceiling. T07 and T10 are simply the two that
did.

This is the strongest signal in the dataset, and it is what the feature addresses.

## 5. Retrieval

| Per run (mean) | Value | Total |
|---|---|---|
| searches | 4.92 | 123 |
| pages read in full | 4.88 | 122 |
| degraded to snippet | 3.12 | 78 |
| duplicates skipped | 1.08 | 27 |
| sources rejected | 17.64 | 441 |
| sources cited | 5.88 | 147 |

**39% of pages could not be read** (78 of 200 attempted). Why:

| Reason | Count |
|---|---|
| HTTP 403 (bot blocking) | **30** |
| empty extraction | 14 |
| non-HTML content (PDF etc.) | 12 |
| HTTP 404 | 10 |
| DNS / connection | 3 |
| HTTP 521 / 999 / 526 / 503 / 406 / 520 / 429 | 9 combined |

403s are the single largest retrieval loss at 38% of failures. Importantly,
**none of these failures caused a run to fail** — the snippet fallback did its
job 78 times. The cost is thinner evidence, not a broken run.

## 6. Citations

| Metric | Value |
|---|---|
| Runs with a citation mismatch | **0** |
| Sources retrieved but never cited | **47 of 111 (42%)** |

Zero mismatches across 19 successful runs: the model never cited a source
number that did not exist. The verification layer found nothing to report,
which is the result you want but worth stating plainly rather than claiming it
as a save.

The 42% figure is the interesting one. **~35,300 content tokens were sent to
the model across the batch and never cited.** That is wasted budget on every
run — and it is the second half of the same problem as §4: the agent is paying
for context it does not use, while sitting flush against a hard ceiling.

## 7. Repeated work — the feature I did *not* build

| Metric | Value |
|---|---|
| Distinct search queries | **123 of 123** |
| Queries issued more than once | **0** |
| Distinct URLs seen | 590 of 615 |
| URLs returned more than once | 22 |

Caching search results is the obvious feature to reach for, and the logs say
**don't**. Across 123 searches there was not a single repeated query. A cache
would have had a 0% hit rate on this workload and added invalidation
complexity for nothing. The 22 repeated URLs are already handled by dedup.

This is the clearest example of the logs overruling intuition, so it is
recorded here rather than quietly dropped.

## 8. Planning

| Plan origin | Count |
|---|---|
| `llm` | **25** |
| `heuristic_fallback` | 0 |

The JSON plan parsed on every run; the repair and heuristic fallback paths
never fired in anger. They stay, because their cost is zero when unused, but
there is no evidence here that they are load-bearing.

## 9. The bug the logs exposed

Separate from the token story, and invisible in the summary statistics:

| Run | Planning retries carrying `"Connection error"` |
|---|---|
| T01 (first run in the process) | 0 |
| T02 … T25 | 1 each |

24 of 25 runs threw away their first LLM call. Full diagnosis, controlled
reproduction and fix in [PHASE2_BUG_REPORT.md](PHASE2_BUG_REPORT.md).

## 10. Behaviour worth noting (not bugs)

* **T25, the nonsense string `asdkjh qwlekjasd zxcvqwe`** — completed in 8.0s
  with 3 sources and 2,983 tokens. The agent searched for gibberish and wrote
  an answer about what it found rather than declining. It did not crash or
  hallucinate, but spending a search budget on a junk input is a guard worth
  considering later.
* **T24, Spanish input** — planned and searched correctly in Spanish; it failed
  only on the daily token limit, not on language handling.
* **Near-duplicate survivors** — in an earlier run, two URLs of the same
  hevoacademy article survived dedup because their titles differed. Rare in
  this batch (27 duplicates caught), but the near-title heuristic has a gap.

## 11. What the analysis says to do

1. **Fix the event-loop client bug** — 24 of 25 runs affected, clear root
   cause, tiny fix. → `PHASE2_BUG_REPORT.md`
2. **Make the token budget respect the provider's real ceiling, and recover
   when it is exceeded** — 100% of failures, 24 of 25 runs sitting within 4% of
   the cap. → `PHASE2_FEATURE_REPORT.md`
3. *Not* caching — 0 of 123 queries repeated.
4. Deferred: 403 mitigation, a guard for nonsense input, tighter near-duplicate
   detection. Real but none of them failed a run.
