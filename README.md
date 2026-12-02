# Web Research Agent

An AI agent that answers a research question from live web sources and writes a
complete, readable trace of everything it did.

> **Measurable outcome:** Given a user's research question, the agent retrieves
> relevant information from multiple live web sources and produces a structured,
> evidence-grounded summary with clickable source references, while recording a
> complete, human-readable execution trace.

That sentence is the contract. Every run either meets it or says why it could not.

---

## Run it in three commands

```bash
pip install -r requirements.txt
cp .env.example .env     # then paste your keys into .env
streamlit run app.py
```

The app opens at <http://localhost:8501>.

Verified from a clean virtual environment on Python 3.12.10 (macOS) — see
[Verification](#verification).

### API keys

| Variable | Purpose | Required? | Where to get it |
|---|---|---|---|
| `TAVILY_API_KEY` | Web search | **Yes** | <https://app.tavily.com/home> — free tier, 1,000 credits/month, no card |
| `GEMINI_API_KEY` | LLM (planning + synthesis) | One of the two | <https://aistudio.google.com/apikey> — free tier |
| `GROQ_API_KEY` | LLM (alternative provider) | One of the two | <https://console.groq.com/keys> — free tier |
| `LLM_PROVIDER` | `gemini` or `groq`; Groq is preferred when both keys are present | No | — |
| `GEMINI_MODEL` / `GROQ_MODEL` | Override the model ID | No | — |
| `MAX_RESULTS_PER_QUERY` | Results requested per search (default 5) | No | — |
| `MAX_SOURCES_TOTAL` | Hard cap on sources per run (default 8) | No | — |
| `FETCH_CONCURRENCY` | Pages fetched at once (default 5) | No | — |
| `FETCH_TIMEOUT_SECONDS` | Per-page timeout (default 10) | No | — |
| `PIPELINE_DEADLINE_SECONDS` | Whole-run deadline (default 120) | No | — |
| `MAX_CONTENT_TOKENS` | Content budget requested for the synthesis prompt (default 5,000) | No | — |
| `PROVIDER_TOKEN_LIMIT` | The provider's per-minute token ceiling (default 8,000 — verified for the Groq free tier). The effective budget is this minus the output reserve. | No | — |
| `OUTPUT_RESERVE_TOKENS` | Tokens held back for the answer (default 3,200, derived from measured maxima) | No | — |
| `LOG_DIR` | Where logs are written (default `logs`) | No | — |

**Without keys the app still starts.** It shows a banner naming the missing key
and where to get it, and disables the Research button. The test suite passes
with no keys at all.

---

## What it does

```
          ┌──────────────┐
  question│  Validation  │  length, control characters, whitespace
          └──────┬───────┘
                 ▼
          ┌──────────────┐
          │   Planning   │  1 LLM call → 3-5 search queries (JSON, defensively parsed,
          └──────┬───────┘  with a deterministic fallback)
                 ▼
          ┌──────────────┐
          │    Search    │  queries run CONCURRENTLY (Tavily)
          └──────┬───────┘  → dedupe by normalised URL + near-identical title
                 ▼
          ┌──────────────┐
          │ Page fetch   │  CONCURRENT, bounded by a Semaphore (default 5)
          └──────┬───────┘  → trafilatura extraction; failures degrade to the snippet
                 ▼
          ┌──────────────┐
          │  Processing  │  relevance score → reject + log reason
          └──────┬───────┘  sanitise injections → fair per-source budget → trim + log
                 ▼
          ┌──────────────┐
          │  Synthesis   │  1 LLM call; sources fenced as untrusted DATA
          └──────┬───────┘
                 ▼
          ┌──────────────┐
          │ Citation     │  every [n] checked against what was really retrieved
          │ verification │  → CITATION_MISMATCH event + UI warning on failure
          └──────┬───────┘
                 ▼
     structured answer + clickable sources + logs/runs/<execution_id>.{jsonl,md}
```

The answer always has the same sections: research question, executive summary,
key findings (with `[n]` markers), detailed explanation, comparisons and
statistics, conflicting information and limitations, conclusion, and a Sources
list built from the retrieval record — not from the model.

---

## Tech stack

| Piece | Choice | Why |
|---|---|---|
| Language | Python 3.11+ | `asyncio` for the concurrent stages; the whole ecosystem below is Python-native |
| UI | Streamlit | a usable product UI in one file, with no front-end build step |
| Search | Tavily (`tavily-python`) | built for agents: clean snippets and URLs instead of HTML to scrape; free tier |
| Fetch | `httpx` (async) + `trafilatura` | async client for bounded concurrency; trafilatura strips nav/ads reliably |
| LLM | `LLMClient` interface + Gemini and Groq adapters | provider choice is a config change, and tests inject a fake instead of patching an SDK |
| Logs | custom JSONL + generated report | the brief asks for a log a stranger can follow; no logging library produces that |
| Tests | `pytest`, `pytest-asyncio`, `respx` | `respx` mocks httpx at the transport layer, so the real client code is exercised |

Full reasoning, with the alternatives rejected, is in
[ARCHITECTURE.md](ARCHITECTURE.md).

---

## Inspecting logs

Every run writes two files to `logs/runs/`:

* `<execution_id>.jsonl` — one JSON event per line, machine-readable.
* `<execution_id>.md` — the same run rendered as a numbered, timed trace.

```bash
python view_logs.py                     # list recent runs
python view_logs.py --failed            # only the runs that failed
python view_logs.py run_20261202_...    # full readable report for one run
```

The Streamlit sidebar lists recent runs, and the "Execution details" expander
links to the files for the run on screen.
See [LOGGING.md](LOGGING.md) for the event catalogue and field reference.

---

## Testing

```bash
pytest -q          # the full mocked suite; needs no API keys
pytest -m live     # live tests; hit real Tavily + LLM APIs and spend credits
```

**Mocked vs live is never blurred.** Every test in `tests/` is mocked — search
responses come from saved fixture payloads, HTTP is intercepted by `respx`, and
the LLM is a scripted fake — *except* `tests/test_smoke_live.py`, which is
marked `@pytest.mark.live` and skips itself unless real keys are present. A
`conftest.py` fixture deletes real keys from the environment for every mocked
test, so they cannot accidentally reach a network.

---

## Verification

Actual output is recorded in [VERIFICATION.md](VERIFICATION.md): the clean-venv
install, the three-command start, the full test run, and a real end-to-end
execution with its log.

---

## Known limitations

Honest list, not marketing:

* **Relevance scoring is keyword-based**, not semantic. A source that answers
  the question in different words can be scored low and dropped. The rejection
  is always logged with its score so you can see it happen.
* **Token estimates for budgeting are ~4 chars/token**, not a real tokenizer.
  Reported usage always comes from the provider; only the budgeting is estimated.
* **Cost is reported as `unavailable`** unless a verified published price has
  been recorded for the model in `src/llm/base.py`. No price is guessed.
* **Paywalled, JS-rendered and bot-blocking pages** cannot be read. The run
  degrades to the search snippet for those sources and says so in the UI.
* **Freshness depends on the search provider's index.** For very recent events
  the agent can only report what the index returned.
* **One search provider.** If Tavily is down, the run fails; there is no
  automatic failover to a second provider.
* **No cross-run caching in Phase 1.** Identical questions re-run everything.
* **Free-tier token limits bound the evidence.** The Groq free tier allows
  8,000 tokens per minute and **200,000 per day** (both verified 2026-12-02),
  so the effective content budget is 4,800 tokens across at most 6 sources.
  A 25-run batch plus validation work exhausts the daily budget. Raise
  `PROVIDER_TOKEN_LIMIT` if your provider allows more.
* **Roughly 42% of retrieved sources are never cited** (measured across 25 runs),
  so a meaningful share of the token budget buys nothing. Documented in
  `PHASE2_LOG_ANALYSIS.md`; not yet addressed.
* **Near-duplicate articles on the same site can both survive.** Dedup catches
  identical normalised URLs and near-identical titles, but the same piece
  published at two URLs with different titles gets through.
* **Prompt-injection defence is layered, not absolute.** Content is fenced,
  instruction-like text is neutralised and the system prompt forbids obeying
  pages — but a sufficiently novel phrasing could still influence the model.
  Citation verification is the backstop.

See [PRIVACY.md](PRIVACY.md) for what each provider sees and what is kept.
