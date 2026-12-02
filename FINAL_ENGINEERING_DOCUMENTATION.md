# Web Research Agent — Engineering Documentation

## A. Project overview

**Measurable outcome, stated before any code was written:**

> Given a user's research question, the agent retrieves relevant information
> from multiple live web sources and produces a structured, evidence-grounded
> summary with clickable source references, while recording a complete,
> human-readable execution trace.

How it works: the question is validated; one LLM call turns it into 3–5 search
queries; those run concurrently against Tavily; the pages found are fetched
concurrently and their main text extracted; sources are scored, sanitised and
budgeted; a second LLM call writes the answer from that content alone. Every
`[n]` citation is then verified programmatically against what was actually
retrieved, and the run is written to a JSONL log plus a readable report.

Two phases, two branches: `main` (`v1.0-phase1`) and `phase-2-improvements`
(`v2.0-phase2`).

## B. Architecture

```
question → validate → plan (LLM) → search ×N concurrent → dedupe → cap
         → fetch ×M concurrent (Semaphore 5) → extract
         → score / sanitise / budget → synthesise (LLM) → verify citations
         → answer + logs/runs/<id>.{jsonl,md}
```

Dependencies run one way: UI → `agent.py` → stage modules → provider adapters.
The UI never calls an API, so the identical pipeline runs from `run_batch.py`.
Stages are sequential because each consumes the previous one's output; all
parallelism lives *inside* the search and fetch stages.

The logging system is the centrepiece. One `ExecutionLogger` per run owns an
execution ID, a monotonic step counter and a single file handle. 24 event types
cover every tool call, LLM call, rejection and failure, each carrying a
plain-English `purpose`, so a reader never needs the source code.

## C. Engineering choices

| Decision | Chosen | Rejected | Why |
|---|---|---|---|
| Language | Python 3.12 | TypeScript | `asyncio` plus trafilatura and all three SDKs are first-class here |
| UI | Streamlit | FastAPI + React; CLI only | Live stage progress with no build step; a reviewer must *see* it work |
| Agent framework | **None** — plain modules | LangChain, LlamaIndex, CrewAI | The pipeline is a fixed 6-stage flow, not open-ended tool choice. A framework would hide exactly what is being graded: the tool calls and their logs |
| Search | Tavily | Brave, SerpAPI, DuckDuckGo, scraping | Built for agents: clean snippets + URLs, free tier. `ddgs` needs no key but is rate-limited enough to poison timing measurements |
| Page fetch | `httpx` async + `trafilatura` | `requests` + readability; Playwright | Real async for bounded concurrency; trafilatura strips boilerplate better. Playwright would render JS pages but adds a browser download to a 3-command setup |
| LLM | `LLMClient` interface, Gemini + Groq adapters | One hardcoded provider | Free tiers differ and fail differently; the interface also makes the LLM trivially fakeable in tests |
| Retrieval design | Plan → multi-query → dedupe → fetch → score | Single search on the raw question | One query returns one angle; multi-part questions need a query per part |
| Relevance | Deterministic keyword coverage | LLM call per source; embeddings | ~3× the LLM cost for a coarse keep/drop decision. Weakness (paraphrase) is documented, and every rejection is logged with its score |
| Citations | Programmatic verification after generation | Trusting the model; self-check | Self-reported checks fail silently. Verification costs <1ms and is logged |
| Logging | Custom JSONL + rendered report | `logging` + JSON formatter; OpenTelemetry | Neither produces a numbered, plain-English narrative; OTel needs a collector to read at all |
| Error handling | Typed exceptions; `run()` never raises | Exceptions reaching Streamlit | Users see a sentence, not a traceback; typed codes give the logs a stable failure taxonomy |
| Tests | pytest + respx + fakes | VCR cassettes; live-only | respx exercises the real client code deterministically; cassettes would commit real page content to the repo |

## D. Privacy

Retrieved web content is treated as customer data throughout.

| Party | Receives | Does not receive |
|---|---|---|
| Tavily | The generated search queries | Keys, page text, the final answer |
| LLM provider | The question, and the extracted text of retrieved pages | Keys, file paths, logs, other runs — each run is stateless |
| Websites fetched | A normal HTTPS GET with an identifying User-Agent | The question, any identifier for the user |

**Stored locally:** `logs/runs/<id>.jsonl` and `.md`. Nothing else leaves the
machine — no telemetry, no analytics, no remote log shipping.

**Logs keep:** the question, the plan and queries, every URL with status and
extracted-text *length*, a 500-character excerpt per page, model, latency,
token counts, the answer, and every rejection with its reason.

**Logs never keep:** API keys or any credential, `*_KEY`/`*_TOKEN`/`*_SECRET`
values, auth headers, or raw page HTML. A `redact()` helper runs on every event
*before* it is written — it replaces string values under credential-shaped keys
and scrubs key-shaped values (`tvly-…`, `AIza…`, `gsk_…`) anywhere in the text,
including inside error messages, which is how keys usually leak into logs.

**Key protection:** keys live only in `.env`, gitignored *before the first
commit*, so no key has ever been in history. Config reaches logs only through
`describe()`, which reports presence, never the value. Mocked tests delete real
keys from the environment. **Retention:** local until `rm -rf logs/runs`.

## E. Concurrency

**In parallel:** the planned search queries (`asyncio.gather` — independent,
and serialising them would multiply the slowest stage by N); page fetches
(`gather` + `Semaphore(5)` — I/O-bound and the largest wall-clock cost); content
extraction (`asyncio.to_thread`, because trafilatura is CPU-bound and
synchronous, and inline it would stall the event loop).

**Must not run in parallel:** plan → search → synthesis, because each needs the
previous output; dedup merging, which holds mutable state and therefore runs in
the single coroutine that merges results *after* the searches return — ordering
is the protection, so no lock is needed; and the synthesis call itself, since
parallel partial summaries would make citation numbering ambiguous.

**Shared mutable state:** the logger's file handle and step counter are guarded
together by a lock, so lines cannot interleave and two events cannot share a
step number — tested with 200 concurrent writes. The semaphore bound protects
open sockets, peak memory, and the hosts being read.

## F. Phase 2 debugging

**Symptom.** Across 25 real runs, the first LLM call of 24 of them failed
instantly with `Connection error` and then succeeded on retry. The user saw
nothing wrong; the answers were correct. Never the first run of a process,
exactly once in every run after.

**Hypothesis.** State carried between runs, not a network fault — because that
pattern is not what flaky networks produce.

**Log evidence.** Failure at **8.7ms** (step 3 → step 4), where the successful
call took 1.87s: the request never left the machine. This *ruled out* provider
flakiness and cold start. The error text ruled out rate limiting — real limits
in the same batch look entirely different and carry numbers
(`429 … TPD: Limit 200000, Used 199153`). The immediately-following retry
succeeding on identical credentials ruled out a bad key.

**Root cause.** `run_sync` calls `asyncio.run()`, creating a new event loop per
run, while `ResearchAgent` cached one provider client whose `httpx` connection
pool holds sockets bound to the loop that opened them. Confirmed by a
controlled reproduction: one client, two `asyncio.run()` calls, second fails
with the exact production error.

**Fix.** Cache clients *per event loop* — reuse within a run, discard between
runs (`src/agent.py`, `_ensure_clients_match_loop`).

**Before/after.** The regression test fails on `v1.0-phase1`
(`assert ['completed','failed'] == ['completed','completed']`) and passes on
`phase-2-improvements`. Live, connection-error retries went from 1 per run to 0.

**Rejected:** a new client per call (throws away reuse *within* a run); one
persistent loop for the process (largest blast radius, changes the API every
caller depends on); leaving it, since the retry recovers — rejected because it
silently consumes the retry budget, so one genuine transient error afterwards
leaves only one attempt, and it fills every log with a warning indistinguishable
from a real fault.

A second, more severe bug was found during validation: a Gemini call hung for
**16 minutes** because the pipeline deadline only wrapped page retrieval. The
deadline now covers the LLM stages; verified live, a run ends cleanly at exactly
180.0s.

## G. Log-driven feature

**Evidence.** 6 of 25 runs failed and **100% of failures were provider
token-limit errors**. Mean content was 4,823 tokens against a 5,000 cap, and
**24 of 25 runs sat within 4% of it** — the budget was not a limit occasionally
approached, it was a target hit almost every run. Two runs crossed the
provider's ceiling: `413 … Limit 8000, Requested 8100`.

**Feature: adaptive context budgeting.** The budget now derives from the
provider's real ceiling minus a reserve sized from measured maxima (largest
completion 2,564; largest prompt overhead 471) → **4,800**, below the 4,998 that
failed. If the provider still rejects the request, the content is shortened to
50% then 25% and retried, logging `CONTEXT_REDUCED`. Source *numbering is
preserved* so every `[n]` stays valid. Surfaced in the UI as a badge.

**Measured.** The question that failed with `ContextTooLargeError` now
completes: 6 sources, 0 citation warnings, 1,713 content tokens.

**The feature I did not build:** caching. Across 123 searches there were
**123 distinct queries and zero repeats** — a cache would have scored 0%. My
first instinct, overruled by the logs.

**Not verified:** the free tier's daily budget ran out before the other five
failing questions could be re-run, and the `CONTEXT_REDUCED` path has never
fired against a real provider — it is covered by tests, not production
evidence.

## H. Testing and results

`pytest -q` → **193 passed, 3 skipped** with no API keys configured (re-verified 2026-12-03; with keys present the three live tests also run: 196 passed). Everything
is mocked (fixture payloads, `respx` transport interception, a scripted fake
LLM) except `tests/test_smoke_live.py`, which is marked `@pytest.mark.live` and
skips itself without keys. A fixture deletes real keys during mocked tests so
they cannot reach a network.

25 live runs: 76% success, mean 12.05s, p95 16.83s, 5,682 tokens/run. Zero
citation mismatches. 39% of pages could not be read (30 × HTTP 403 the largest
cause) — none failed a run, because the snippet fallback absorbed all 78.

**Known limitations:** relevance scoring is keyword-based, not semantic; 42% of
retrieved sources are never cited (~35,300 wasted tokens — the largest
remaining inefficiency); cost is reported `unavailable` because no published
price could be verified for the models in use; free-tier quota is the binding
constraint on everything.

## I. Coding assistant disclosure

Claude Code was used throughout — scaffolding, implementation, debugging and
these documents. I directed the work, chose the design constraints, and verified
every claim against real output. Mistakes it actually made and that were caught:

1. **Invented model IDs from stale knowledge.** `llama-3.3-70b-versatile` (404
   on Groq) and `gemini-2.5-flash` (retired — still *listed* by `models.list()`
   but 404 on use). Fixed by probing the live APIs and adding a call-time
   fallback chain.
2. **URL dedup treated `http://` and `https://` as different pages** — caught
   by a smoke test before it shipped.
3. **Redaction destroyed its own diagnostics**, turning
   `tavily_api_key_present: true` and `max_content_tokens: 12000` into
   `[REDACTED]`. Fixed to redact only string values.
4. **The report summed concurrent work**, showing 10.5s for a stage that took
   3.0s of wall clock, and counted retry notices as fetch failures.
5. **An invalid API key surfaced as "No web sources were found"**, sending the
   user to rewrite their question instead of fixing the key.
6. **Budget was handed out in rank order**, letting two long pages consume all
   of it and starving six relevant sources (2 of 8 kept; now 6).
7. **Over-confident error classification**: HTTP 413 was declared permanently
   non-retryable from reasoning alone; later evidence showed near-identical
   prompts both succeeding and failing.
8. **A test asserted the old, worse behaviour** and failed once budgeting was
   fixed — it had encoded the bug as the contract.
9. **Token estimation used floor division**, clipping a few characters off
   sources that were meant to fit whole.
10. **The pipeline deadline did not cover LLM calls** — only found when a real
    provider hung for 16 minutes.

The pattern worth naming: the assistant was reliable at writing code and
unreliable at *knowing facts about the outside world*. Every genuine defect
above was caught by running the thing and reading its output — not by review.

## J. Conclusion

The agent is the small part. What this demonstrates is the loop around it:
state an outcome that can be checked, instrument it so a stranger can follow a
run, then let the logs — not intuition — decide what to fix and build. The logs
chose the bug (24 of 25 runs, invisible to users), chose the feature (100% of
failures were token limits), and vetoed the one I would have built on instinct
(0 of 123 queries repeated). Where evidence ran out, this document says so.
