# Phase 2 — Log-driven feature

**Feature:** adaptive context budgeting — size the prompt to the provider's
real token ceiling, and when the provider still rejects it, shorten the
retrieved content and retry instead of failing the run.

---

## 1. The problem the logs showed

From the 25-run batch (`PHASE2_LOG_ANALYSIS.md` §3–4):

| Evidence | Value |
|---|---|
| Runs that failed | 6 of 25 (24%) |
| Failures that were **provider token-limit errors** | **6 of 6 (100%)** |
| Runs whose content sat at or above 4,800 tokens | **24 of 25** |
| Mean content tokens per run | 4,823 of a 5,000 cap |
| Max content tokens | 4,998 |
| Content tokens sent but never cited | **~35,300 (42% of sources)** |

Not one failure came from retrieval, parsing, extraction or citation handling.
The pipeline never broke. What broke was the agent's relationship with its
provider's token quota.

The two HTTP 413 failures, with real provider text:

```
T07  Groq rejected the request as too large: Error code: 413 -
     'Request too large for model `openai/gpt-oss-120b` ... on tokens per minute
      (TPM): Limit 8000, Requested 8100'
T10  ... Limit 8000, Requested 8695
```

Both reached synthesis with the budget fully spent at **4,998 of 5,000**.

## 2. Why it matters

The budget was never a limit the agent occasionally approached — it was a
target it hit on almost every run. 24 of 25 runs pushed content to within 4% of
the cap, so any run whose prompt overhead or output ran slightly long crossed
the provider's hard ceiling. T07 and T10 are just the two that did. Every other
run was one unlucky page away from the same failure.

Worse, the failure mode was total: a 413 at the synthesis step throws away
*everything* — the plan, 5 searches, 8 page fetches, ~12 seconds of work and
the provider tokens already spent on planning. The user gets nothing.

## 3. Alternatives considered

| Option | Why rejected |
|---|---|
| **Cache search results** | The logs kill it: **0 of 123 queries repeated**. A cache would have had a 0% hit rate on this workload. This was my first instinct and the data overruled it. |
| **Just lower `MAX_CONTENT_TOKENS` to a safe constant** | Treats the symptom and costs evidence on every run to protect against the worst case. It also silently breaks the moment someone switches to a provider with a different ceiling — the constant encodes a fact about Groq in a setting that claims to be about content. |
| **Drop the lowest-ranked sources when too large** | Breaks citation integrity. Source numbering is assigned before generation; removing source 5 either renumbers (invalidating the model's `[n]` markers) or leaves a hole. Truncating every source keeps all 6 citable. |
| **Retry the identical request after a wait** | Would not have helped T07/T10: the request exceeded a per-request ceiling, so an unchanged retry fails identically. (It is right for a true 429, which is handled separately.) |
| **Count tokens exactly with a tokenizer** | Adds a dependency and a model-specific vocabulary for a budgeting decision that only needs to be approximately right. The reactive half makes exactness unnecessary. |

## 4. What was built

**(a) Proactive — the budget respects the provider, not just the operator.**

`Config.effective_content_budget` derives the cap from the provider's real
ceiling rather than trusting `MAX_CONTENT_TOKENS` alone:

```python
headroom = self.provider_token_limit - self.output_reserve_tokens
return max(500, min(self.max_content_tokens, headroom))
```

The reserve (3,200) is derived from measured maxima in the batch — the largest
completion was 2,564 tokens and the largest prompt overhead above the content
estimate was 471 — not from a guess. With Groq's verified 8,000 TPM ceiling
this yields **4,800**, below the 4,998 that failed in production.

**(b) Reactive — a rejection shortens the content instead of ending the run.**

In `src/summarizer.py`, a 413 is caught and the content cut to 50%, then 25%,
retrying each time. **Source numbering is preserved** — every source stays in
the prompt, just shorter — so the model's `[n]` markers remain valid and all
sources stay citable. A `CONTEXT_REDUCED` event records the before/after token
counts and the provider's own error text.

**(c) Visible in the UI.**

```
ℹ️ Context auto-reduced. The model provider rejected the first request as too
   large, so the agent shortened the retrieved content to 50% (2,400 content
   tokens) and retried — instead of failing the run. All 6 sources are still
   cited below.
```

plus a **Context sent: N tokens** line in *Execution details*.

**Files changed:** `src/config.py`, `src/summarizer.py`, `src/agent.py`,
`src/logging_system/events.py` (new `CONTEXT_REDUCED` event), `app.py`.

**Tests added:** `tests/test_context_budget.py` — 10 tests covering the budget
arithmetic, the shrink preserving numbering, escalation through both factors,
citations surviving a shrink, and a plain `LLMError` *not* being mistaken for
an oversized prompt.

## 5. Measured before and after

### The budget now binds

```
effective content budget: 4800   (was 5000; T07 and T10 failed at 4998)
```

### Re-running the questions that failed

Same questions, same code path, same provider.

**The one question I could re-run against a live provider before the free
tier's daily budget ran out** — T07, `"What is the maintenance history of the
Pelton turbines at the Walchensee power plant?"`:

| | Before (`v1.0-phase1`) | After (`phase-2-improvements`) |
|---|---|---|
| Status | ❌ `ContextTooLargeError` | ✅ **completed** |
| Content tokens | 4,998 (budget 5,000) | 1,713 (budget 4,800) |
| Prompt / completion tokens | — (request rejected) | 2,868 / 1,141 |
| Sources cited | — | 6 |
| Citation warnings | — | 0 |
| Duration | 9.8s (wasted) | 11.9s (useful) |
| Run | `run_20261202_090715_42dba9ef` | `run_20261202_101943_206c0d3c` |

Real log lines from the "after" run:

```json
{"event": "CONTENT_PROCESSED", "stage": "analysing", "sources_kept": 6, "estimated_content_tokens": 1713, "token_budget": 4800}
{"event": "LLM_CALL_COMPLETED", "stage": "summarising", "prompt_tokens": 2868, "completion_tokens": 1141}
{"event": "CITATION_VERIFIED", "stage": "verifying", "cited": [2, 6]}
{"event": "RUN_COMPLETED", "total_duration_ms": 11887.21, "context_scale": 1.0, "content_tokens_sent": 1713}
```

### What I could NOT measure, and why

**I could not re-run all 6 previously failing questions against a live
provider.** This is stated plainly rather than worked around:

* **Groq** — the free tier's **daily** budget was exhausted by the 25-run batch
  plus this validation work. All 6 re-runs failed with
  `429 ... tokens per day (TPD): Limit 200000, Used 199477–199986`. That is a
  budget fact, not a regression: the runs never reached the code under test.
* **Gemini** — the fallback provider did not respond at all. A run with a 180s
  deadline ended at exactly 180.0s with the sources retrieved and no answer.

So the live before/after rests on **one** question, not six. The remaining
validation is deterministic: `tests/test_context_budget.py` drives the full
shrink-and-retry path against a fake provider that rejects anything above a
ceiling, asserting that the content shrinks, the retry succeeds, numbering
survives and `CONTEXT_REDUCED` is logged with real before/after counts.

**The `CONTEXT_REDUCED` path has not yet fired against a real provider.** It is
covered by tests, not by production evidence. I am not claiming otherwise.

### Regression check

The feature changed the shared synthesis path, so the whole suite was re-run:

```
$ pytest -q -m "not live"
144 passed, 1 warning
```

No existing behaviour changed: `context_scale` is 1.0 and no `CONTEXT_REDUCED`
event is emitted on a normal run (`test_a_normal_run_is_untouched`).

## 6. Honest assessment

**What this fixes:** the 413 class of failure — 2 of 25 runs — and it removes
the standing risk that produced them, since 24 of 25 runs were within 4% of the
cap. The lower budget costs evidence (4,800 vs 5,000 content tokens, ~4%) in
exchange for runs that finish.

**What this does not fix:** the 4 daily-quota failures, which are a free-tier
budget limit no code change can address. A paid tier or a second provider is
the answer there, and `LLM_PROVIDER` already allows the latter.

**What I would do next, on this evidence:** the 42% of retrieved content that
is never cited (~35,300 tokens across the batch) is the largest remaining
waste. Spending fewer tokens per source — or ranking harder before synthesis
rather than truncating during it — would buy back the evidence this feature
gives up, and reduce daily-quota pressure at the same time. That needs its own
measurement, so it is named here rather than half-built.
