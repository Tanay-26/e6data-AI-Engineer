# Phase 1 "before" evidence — do not modify

These are unedited logs from the 25-run Phase 2 batch, produced by the code at
tag `v1.0-phase1`. They are committed so the before/after can be shown side by
side without re-running anything.

| File | Shows |
|---|---|
| `T02_*` | **The bug.** Step 3 `LLM_CALL_STARTED` (planning) → step 4 `LLM_RETRY` 7ms later with `"Groq call failed: Connection error."` → step 5 retries and succeeds. Every run after the first in a process did this. |
| `T07_*` | A run killed by the provider's per-minute token limit: `413 ... Limit 8000, Requested 8100`. |
| `T21_*` | A run killed by the provider's per-**day** token limit: `429 ... tokens per day (TPD): Limit 200000`. |

The matching "after" logs are in `../phase2_after_fix/`.

Reproduce the view with:

    python view_logs.py --runs-dir logs/samples/phase1_bug_evidence <execution_id>
