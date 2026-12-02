# Architecture

> **Measurable outcome:** Given a user's research question, the agent retrieves
> relevant information from multiple live web sources and produces a structured,
> evidence-grounded summary with clickable source references, while recording a
> complete, human-readable execution trace.

---

## 1. Components

| Module | Responsibility | Does not |
|---|---|---|
| `app.py` | Streamlit presentation; drives `ResearchAgent` | call any API directly |
| `src/agent.py` | Stage ordering, timing, progress, run-level logging | perform I/O itself |
| `src/planner.py` | Input validation; question → research plan | trust the model's JSON |
| `src/search.py` | Tavily calls, concurrency, dedup, caps | fetch pages |
| `src/fetcher.py` | Bounded concurrent fetch + content extraction | decide relevance |
| `src/processor.py` | Scoring, injection sanitising, token budgeting | call the model |
| `src/summarizer.py` | Synthesis prompt, output contract, citation verification | pick sources |
| `src/llm/` | `LLMClient` interface + Gemini/Groq/OpenRouter adapters and the fallback chain | know about research |
| `src/logging_system/` | Events, JSONL writer with redaction, report renderer | — |
| `src/config.py` | Env loading, validation, secret-safe description | log secrets |

The dependency direction is one-way: UI → agent → stage modules → adapters.
Nothing below the agent knows the UI exists, which is why the same pipeline
runs unchanged from `run_batch.py`.

## 2. Data flow

```
question
  → validate_question()            reject early, with a friendly message
  → create_plan()                  LLM (JSON) ─┬─ parse → repair → heuristic fallback
  → search_all()                   N queries CONCURRENTLY → merge → dedupe → cap
  → fetch_all()                    M pages CONCURRENTLY (Semaphore) → extract
  → process_sources()              score → reject → sanitise → budget → number [1..n]
  → summarise()                    LLM (prose) with sources fenced as untrusted data
  → verify_citations()             every [n] checked against the retrieval record
  → RunResult + logs/runs/<id>.{jsonl,md}
```

Each stage consumes the previous stage's output, so the stages themselves are
strictly sequential. All the parallelism lives *inside* two of them.

## 3. Retrieval design

**Why plan first.** A single search on the raw question returns one angle. The
planner produces 3-5 queries covering different angles, and multi-part questions
get a query per part. The plan is logged verbatim, so a bad answer can be traced
to a bad query rather than guessed at.

**Why dedupe twice.** Different queries surface the same page, and the same
article is republished on mirrors with different URLs. Normalised-URL matching
catches the first (scheme, `www.`, trailing slash, fragment, tracking params,
query order); near-identical-title matching catches the second. Both are logged
as `DUPLICATE_DETECTED` with the reason, so over-aggressive dedup is visible.

**Why fetch pages at all, when Tavily returns snippets.** A snippet is one or
two sentences — enough to rank a source, not enough to ground a claim. Full
text is fetched where possible, and the snippet is the *fallback*, flagged in
the UI and the Sources list so the reader knows the evidence is thinner.

**Why failure degrades instead of aborting.** Roughly one source in several
will 403, time out or be JS-only. Losing the run over one unreachable page
would be the wrong trade; losing one source and saying so is the right one.

**Why the token budget is shared evenly.** Handing each source whatever budget
remained, in rank order, let the first one or two long pages consume all of it:
a real run (`run_20261202_073226_46e7bd6b`) kept 2 of 8 relevant sources, and
every drop was budget-driven rather than relevance-driven. The budget is now
divided evenly across the top `MAX_SOURCES_IN_PROMPT` (6) sources, and the share
short sources do not use is redistributed to longer ones. The same question
then kept 6 sources.

**Why relevance scoring is deterministic.** An LLM relevance call per source
would roughly triple the LLM cost of a run for a coarse keep/drop decision.
The keyword-coverage score is cheap, reproducible from the log, and its
threshold is one configurable number. Its weakness (semantic paraphrase) is in
the README's limitations, and every rejection is logged with its score.

## 4. LLM integration

Two calls per run: planning (JSON mode) and synthesis (prose). Both go through
`LLMClient.complete()`, which returns an `LLMResponse` carrying text, provider,
model, latency, retry count, token usage and estimated cost.

* **Usage is never invented.** If the provider does not return token counts the
  log records `"usage": "unavailable"` with the reason.
* **Cost is never invented.** `PRICE_TABLE` in `src/llm/base.py` holds only
  prices read from a provider's own page, with the date. It is currently empty,
  because on 2026-12-02 neither provider's public pricing page listed the model
  IDs in use (Google's page now lists Gemini 4/3.8/3.6 models; Groq's `/pricing`
  URL served only marketing copy). So runs report cost as `unavailable` with
  that reason, rather than a plausible-looking guess.
* **Model IDs drift.** The Gemini adapter calls `models.list()` on first use and,
  if the configured ID is not available for that key, picks the best available
  Flash-class model and records the substitution in the log
  (`model_resolution`). This was added after the pricing check showed the model
  landscape had moved past the ID in the documentation.
* **Retries live in one place.** Adapter-level retry is disabled (`max_retries=0`
  on Groq) so that backoff, jitter and the `LLM_RETRY` / `RATE_LIMIT_HIT` events
  all come from `utils.retry_async`. Two retry layers would hide attempts from
  the log.

### Provider fallback

`FallbackLLMClient` wraps an ordered chain of adapters. On a failure it asks
`is_temporary()` whether another provider is worth trying: rate limits, quota
exhaustion and upstream 5xx say yes; `LLMAuthError`, `ContextTooLargeError` and
any non-`LLMError` exception (which means a bug here, not there) say no. Each
provider is attempted **at most once per call**, so the chain terminates by
construction — per-provider retries with backoff still happen one level up in
`utils.retry_async`, which keeps the two concerns separate.

The chain is built per run, so the `on_fallback` callback can write a
`PROVIDER_FALLBACK` event into that run's log with the provider, model, reason
and error — never the key.

## 5. Logging design

The brief says "a log a stranger could follow". That drove three decisions:

1. **Two artefacts per run.** JSONL for machines (Phase 2 analysis, the viewer)
   and a rendered `.md` report for humans, with numbered steps, aligned timings
   and a plain-English `why:` line under every step. A reader never needs the
   source code to know what a step was for.
2. **One logger per run, with a lock.** Concurrent fetches log from many tasks.
   A `threading.Lock` guards the step counter and the single file handle
   together, so lines cannot interleave and two events cannot share a step
   number. `tests/test_logging.py` fires 200 concurrent writes and asserts both.
3. **Redaction before write, not after.** `redact()` runs on every event. It
   replaces string values under credential-shaped keys and scrubs key-shaped
   values anywhere in the text. It deliberately leaves booleans and numbers
   alone — an early version redacted `tavily_api_key_present: true` and
   `max_content_tokens: 12000`, destroying exactly the diagnostics the log
   exists to provide.

Raw page HTML is never logged: the event keeps the content *length* plus a
bounded 500-character excerpt.

## 6. Concurrency

**Runs in parallel**

| What | Mechanism | Why | What the bound protects |
|---|---|---|---|
| The planned search queries | `asyncio.gather` | They are independent; serialising them would multiply the slowest stage by N | Bounded by the plan's 3-5 queries |
| Page fetches | `asyncio.gather` + `Semaphore(5)` | Fetching is I/O-bound and dominates wall-clock time | Open sockets, peak memory, and politeness to the hosts being read |
| Content extraction | `asyncio.to_thread` | `trafilatura` is CPU-bound and synchronous; inline it would stall the loop | The default thread pool |

**Must not run in parallel**

* **Plan → search → synthesis.** Each needs the previous one's output. There is
  no speculative searching before the plan exists.
* **Dedup merging.** The `Deduplicator` holds mutable state (seen URLs, seen
  titles). It runs in the single coroutine that merges results *after* the
  concurrent searches have returned, so it needs no lock — the ordering is the
  protection.
* **Log writes.** Genuinely concurrent, so the file handle and step counter are
  lock-protected rather than ordered.
* **A second LLM call during synthesis.** One synthesis call owns the answer;
  parallel partial summaries would make citation numbering ambiguous.

**Shared mutable state:** the logger's file handle and step counter (lock), the
dedup sets (single-coroutine ordering), and the fetch semaphore (asyncio
primitive). `RunResult` is written only by the orchestrating coroutine.

A whole-run deadline (`PIPELINE_DEADLINE_SECONDS`) wraps the fetch stage in
`asyncio.wait_for`, so a pathological set of slow hosts cannot hang the UI.

## 7. Decision table

| Decision | Chosen | Alternatives rejected | Why |
|---|---|---|---|
| Language | Python 3.11+ | TypeScript/Node | `asyncio` plus trafilatura, and all three SDKs are first-class in Python |
| UI | Streamlit | FastAPI + React; a CLI only | A reviewer must *see* the agent work in a video; Streamlit gives live stage progress with no build step |
| Agent framework | None — plain modules | LangChain, LlamaIndex, CrewAI | The pipeline is a fixed 6-stage flow, not open-ended tool choice. A framework would hide exactly what is graded: the tool calls and their logs |
| Search | Tavily | Brave, SerpAPI, DuckDuckGo (`ddgs`), raw scraping | Built for agents: clean snippets + URLs, free tier, no key-less rate-limit lottery. `ddgs` needs no key but is heavily rate-limited, which would poison the Phase 2 timings |
| Page fetch | `httpx` async + `trafilatura` | `requests` + readability; Playwright | httpx gives real async for bounded concurrency; trafilatura beats readability on boilerplate removal. Playwright would render JS pages but adds a browser download to a three-command setup |
| LLM | Interface + Gemini/Groq/OpenRouter adapters | A single hardcoded provider | Free tiers change and rate-limit differently; the interface also makes the LLM trivially fakeable in tests |
| OpenRouter client | Official `openai` SDK pointed at `openrouter.ai/api/v1` | Hand-rolled `httpx` calls | OpenRouter is OpenAI-compatible by design; the SDK already handles auth, serialisation and typed errors. Hand-rolling would re-implement that and drift |
| Fallback trigger | Only temporary errors (429, quota, 5xx) | Falling back on any exception | A rejected key or malformed request fails identically on the next provider. Falling back would convert a loud, fixable error into a silent one and burn a second quota doing it |
| Planning output | JSON mode + repair + heuristic fallback | Trusting JSON mode; a retry loop | Models still emit fenced or trailing-comma JSON. Three layers mean a garbled plan degrades the queries instead of failing the run |
| Relevance | Deterministic keyword coverage | An LLM call per source; embeddings | ~3x cost for a coarse decision; embeddings add a model and a dependency for marginal gain at 8 sources |
| Citations | Programmatic verification after generation | Trusting the model; asking it to self-check | Self-reported checks fail silently. Verification is deterministic, logged, and surfaced as a UI warning |
| Logging | Custom JSONL + rendered report | `logging` + JSON formatter; OpenTelemetry | Neither produces a numbered, plain-English narrative; OTel needs a collector to read at all |
| Error handling | Typed exceptions; `run()` never raises | Letting exceptions reach Streamlit | Users must see a sentence, not a traceback; the typed `code` also gives the log a stable failure taxonomy |
| Tests | pytest + respx + fakes | Recorded cassettes (VCR); live-only tests | respx exercises the real client code deterministically; cassettes would embed real page content (and possibly PII) in the repo |
| Concurrency | asyncio + Semaphore | Threads; unbounded gather | One event loop for I/O-bound work; the bound is what keeps the agent polite and memory flat |
| Config | Validated dataclass over `os.environ` | Reading `os.getenv` at point of use | Fails loudly at startup instead of halfway through a run, and gives one secret-safe `describe()` for the log |

## 8. What was verified, and when

Checked on **2026-12-02** before committing to these dependencies:

* **Tavily** — docs state 1,000 free credits/month, no card required; advanced
  search costs 2 credits, basic 1. The agent uses basic depth.
* **Gemini** — `google-genai` 3.6.1 installed; `Client(api_key=...)` and
  `models.generate_content(model=, contents=, config=GenerateContentConfig(...))`
  signatures confirmed by introspection. The public pricing page no longer lists
  `gemini-2.5-flash`, which is why model IDs are resolved at runtime.
* **Groq** — `groq` 1.7.0 installed; `AsyncGroq(api_key=, max_retries=)` and the
  OpenAI-style `chat.completions.create` confirmed by introspection. A free tier
  exists; the exact per-model limits are account-specific and shown in the Groq
  console, so no limit numbers are quoted here.
* **Versions pinned** in `requirements.txt` are the versions actually installed
  and tested, taken from `pip freeze`.
