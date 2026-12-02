# Phase 2 — Bug report

**One line:** every research run after the first in a process threw away its
first LLM call, because a cached HTTP client outlived the event loop it was
created on.

This bug was not planted. It was found by reading the logs of the 25-run batch
in `logs/phase2_batch.csv`, and it had been present since `v1.0-phase1`.

---

## A. Symptom

In the Phase 2 batch, the first LLM call of nearly every run failed instantly
and then succeeded on retry.

* **What the user saw:** nothing wrong. The runs completed and the answers were
  correct. The cost was hidden: one wasted network round trip, one wasted retry,
  and ~150–500ms of backoff sleep on every run.
* **Where it showed up:** `LLM_RETRY` events at the `planning` stage carrying
  `"error": "Groq call failed: Connection error."`
* **Scale:** **24 of the 25 runs.** Never the first run of a process.

| Run | Planning retries |
|---|---|
| T01 (first run in the process) | **0** |
| T02 … T25 | **1 each** |

That shape — *first run clean, every subsequent run identical* — is what made
this a bug rather than network noise. Flaky networks do not skip exactly the
first run of a process and then fail exactly once in each of the next 24.

## B. Hypothesis

State carried between runs, not a network fault.

Reasoning: `run_batch.py` reuses one `ResearchAgent` across questions.
`ResearchAgent.run_sync` calls `asyncio.run()`, which creates a **new** event
loop per run and closes it afterwards. `ResearchAgent` caches its LLM client in
`self._llm`. The Groq SDK wraps an `httpx.AsyncClient`, whose connection pool
holds keep-alive sockets bound to the loop that opened them. On run 2 the cached
client would try to reuse a socket attached to a closed loop → immediate
failure, then success on retry once httpx discards the dead connection.

Competing explanations considered: Groq server-side flakiness; a cold-start
handshake; rate limiting.

## C. Log evidence

**Real, unedited lines** from `T02` (`run_20261202_090102_8c9553b7`, preserved at
`logs/samples/phase1_bug_evidence/`):

```json
{"timestamp": "2026-12-02T14:31:02.693407+05:30", "event": "LLM_CALL_STARTED", "step": 3, "status": "ok", "stage": "planning", "provider": "groq", "model": "openai/gpt-oss-120b"}
{"timestamp": "2026-12-02T14:31:02.702126+05:30", "event": "LLM_RETRY", "step": 4, "status": "warning", "stage": "planning", "provider": "groq", "model": "openai/gpt-oss-120b", "attempt": 1, "retry_in_seconds": 0.15, "error": "Groq call failed: Connection error."}
{"timestamp": "2026-12-02T14:31:02.849613+05:30", "event": "LLM_CALL_STARTED", "step": 5, "status": "ok", "stage": "planning", "provider": "groq", "model": "openai/gpt-oss-120b"}
{"timestamp": "2026-12-02T14:31:04.721578+05:30", "event": "LLM_CALL_COMPLETED", "step": 6, "status": "ok", "stage": "planning", "provider": "groq", "model": "openai/gpt-oss-120b", "prompt_tokens": 331}
```

### What this evidence supports

* **Failure at 8.7ms** (step 3 → step 4). A request that reached Groq and came
  back rejected could not complete in 8.7ms — the successful call at step 5→6
  took **1.87 seconds**. The failure never left the machine. → *local state, not
  the provider.*
* **`Connection error`**, httpx's wrapper for a transport that could not be
  used — not an HTTP status, so the server never answered.
* **Always the first call of a run**, never later calls in the same run, which
  share the same loop.

### What this evidence rules out

* **Provider flakiness / cold start** — ruled out by the 8.7ms timing and by
  perfect regularity: 0 retries in T01, exactly 1 in each of T02–T25. A flaky
  provider does not fail exactly once per run, always on the first call.
* **Rate limiting** — ruled out by the error text. Real rate limits in this same
  batch look completely different and carry numbers:
  `429 ... tokens per day (TPD): Limit 200000, Used 199153` (T21).
* **A bad API key or config** — ruled out because the immediately following
  retry, with identical credentials, succeeded.

### Controlled reproduction

The log evidence is circumstantial, so I reproduced the cause in isolation:
one cached client, two separate `asyncio.run()` calls, nothing else different.

```
=== REPRODUCTION: one cached client, two separate asyncio.run() loops ===
httpx.AsyncClient id: 4338976960

Loop 1 (asyncio.run #1):
  call-1: SUCCESS -> 'OK'
Loop 2 (asyncio.run #2, same client object):
  call-2: FAILED  -> LLMError: Groq call failed: Connection error.
```

Same object, same key, same prompt; the only variable is the event loop. This
is the production error exactly, on demand.

## D. Root cause

`src/agent.py` — `ResearchAgent.__init__` cached the provider client in
`self._llm` (and `self._search`) for the lifetime of the agent, while
`run_sync` created a fresh event loop per run:

```python
def run_sync(self, question, *, progress=None) -> RunResult:
    return asyncio.run(self.run(question, progress=progress))   # new loop each call

def _llm_client(self) -> LLMClient:
    if self._llm is None:                 # cached across loops
        self._llm = build_llm_client(self.config)
    return self._llm
```

In plain language: the agent kept an open phone line between calls, but each run
moved to a different building. The line was still in the object, just no longer
connected to anything. The first call of each run discovered that; the retry
dialled afresh and worked — which is why the fault stayed invisible.

## E. Fix

`src/agent.py`: remember which event loop the lazily-built clients belong to, and
discard them when the loop changes. Connection reuse is kept *within* a run,
where it pays; the clients are dropped *between* runs, where reuse cannot work.

```python
def _ensure_clients_match_loop(self) -> None:
    try:
        loop_id = id(asyncio.get_running_loop())
    except RuntimeError:
        return
    if self._client_loop_id is None:
        self._client_loop_id = loop_id
        return
    if loop_id != self._client_loop_id:
        if not self._llm_injected:
            self._llm = None
        if not self._search_injected:
            self._search = None
        self._client_loop_id = loop_id
```

Called once at the top of `run()`. Clients injected by a caller (tests) are
marked and never discarded.

**Tests added:** `tests/test_event_loop_reuse.py` (3 tests). The fake client
reproduces the real contract — it refuses any call from a different event loop
than the one it was first used on — so the regression is covered deterministically
with no network.

## F. Before and after

**Proof the regression test actually catches the bug** — the same test file run
on both branches:

```
=== ON v1.0-phase1 (the buggy code) ===
>       assert statuses == ["completed", "completed"]
E       AssertionError: assert ['completed', 'failed'] == ['completed', 'completed']
E         At index 1 diff: 'failed' != 'completed'
1 failed, 2 passed, 1 warning in 0.39s

=== back on phase-2-improvements (fixed) ===
3 passed, 1 warning in 0.17s
```

**Live behaviour, two consecutive `run_sync()` calls against the real API:**

| | v1.0-phase1 | phase-2-improvements |
|---|---|---|
| Connection-error retries, run 1 | 0 | 0 |
| Connection-error retries, run 2 | 1 | **0** |

```
=== two consecutive run_sync() calls with the fix ===
  run 1: llm_retries=4 connection_errors=0
  run 2: llm_retries=4 connection_errors=0
```

(The `llm_retries` in that output are genuine provider rate limits — the Groq
free tier's daily token budget was exhausted at the time. The number that
matters, `connection_errors`, is 0 in both runs; it was 1 in run 2 before.)

The original logs are preserved and committed at
`logs/samples/phase1_bug_evidence/` and are never regenerated.

## G. Rejected alternatives

**1. Build a new client for every LLM call.**
Rejected: correct but wasteful. It throws away connection reuse *within* a run,
where both calls share one loop, adding a TLS handshake to the planning and
synthesis calls alike. It also would not have fixed the search client. Fixing
the lifetime at the right scope beats sidestepping it.

**2. Keep one event loop alive for the whole process** (replace `asyncio.run`
with a persistent loop, or make the agent async-only and let callers own the
loop).
Rejected: largest blast radius for the least benefit. It changes the public
API that Streamlit, `run_batch.py` and every test depend on, and leaks loop
lifetime management into every caller. It would also hide rather than fix the
underlying assumption — the next cached resource would break the same way under
a caller that *does* use separate loops.

**3. Leave it: the retry already recovers.**
Rejected on evidence. It is a real cost on every run (a round trip plus
150–500ms of backoff), and more importantly it *consumes the retry budget*. The
agent allows 3 attempts; burning one on a self-inflicted failure means a single
genuine transient error afterwards leaves only one attempt. It also fills every
log with a spurious warning, which is corrosive for a project whose deliverable
is a log a stranger can follow — a reader cannot tell this noise from a real
provider fault.

**4. Catch `Connection error` and retry without backoff.**
Rejected: treats the symptom, keeps the broken state, and makes the logs lie in
a new way. It would also mask a genuine network outage, which produces the same
message.
