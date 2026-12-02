# Web Research Agent

An AI agent that answers a research question from live web sources and writes a
complete, readable trace of everything it did.

> **Measurable outcome:** Given a user's research question, the agent retrieves
> relevant information from multiple live web sources and produces a structured,
> evidence-grounded summary with clickable source references, while recording a
> complete, human-readable execution trace.

That sentence is the contract. Every run either meets it or says why it could not.

---

## Prerequisites

* **Python 3.11 or newer** (verified on 3.12.10).
* A **Tavily** API key (required — web search) and **at least one** LLM key:
  Groq, OpenRouter or Gemini. All three have free tiers; see
  [API keys](#api-keys) below.
* No database, container or build step.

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
| `GEMINI_API_KEY` | LLM (planning + synthesis) | One of the three | <https://aistudio.google.com/apikey> — free tier |
| `GROQ_API_KEY` | LLM (alternative provider) | One of the three | <https://console.groq.com/keys> — free tier |
| `OPENROUTER_API_KEY` | LLM (alternative provider) | One of the three | <https://openrouter.ai/keys> — free models available |
| `LLM_PROVIDER` | `groq`, `openrouter` or `gemini`. If unset, the first of those with a key is used | No | — |
| `GEMINI_MODEL` / `GROQ_MODEL` / `OPENROUTER_MODEL` | Override the model ID | No | — |
| `OPENROUTER_BASE_URL` | Defaults to `https://openrouter.ai/api/v1` | No | — |
| `ENABLE_PROVIDER_FALLBACK` | Try another configured provider on a rate limit or outage (default `true`) | No | — |
| `MAX_RESULTS_PER_QUERY` | Results requested per search (default 5) | No | — |
| `MAX_SOURCES_TOTAL` | Hard cap on sources per run (default 8) | No | — |
| `FETCH_CONCURRENCY` | Pages fetched at once (default 5) | No | — |
| `FETCH_TIMEOUT_SECONDS` | Per-page timeout (default 10) | No | — |
| `PIPELINE_DEADLINE_SECONDS` | Whole-run deadline (default 120) | No | — |
| `MAX_CONTENT_TOKENS` | Content budget requested for the synthesis prompt (default 5,000) | No | — |
| `MAX_OUTPUT_TOKENS` | Output budget for the answer (default 8,000). Too low and the answer is cut off mid-sentence; the UI warns when that happens | No | — |
| `PROVIDER_TOKEN_LIMIT` | The provider's per-minute token ceiling (default 8,000 — verified for the Groq free tier). The effective budget is this minus the output reserve. | No | — |
| `OUTPUT_RESERVE_TOKENS` | Tokens held back for the answer (default 3,200, derived from measured maxima) | No | — |
| `LOG_DIR` | Where logs are written (default `logs`) | No | — |

### Which providers are required

**Tavily is required** — there is no alternative search provider. For the LLM
you need **at least one** of Groq, OpenRouter or Gemini; the rest are optional
and become automatic fallbacks.

### Using OpenRouter

1. Get a key at <https://openrouter.ai/keys>.
2. Paste it into `.env` after `OPENROUTER_API_KEY=` — nothing else to edit.
3. Optionally set `LLM_PROVIDER=openrouter` to make it the primary provider.
   Otherwise it is used as a fallback when another provider is rate-limited.
4. Restart the app.

The configured model is **`nvidia/nemotron-3.5-super-vl:free`**. It was picked
by querying OpenRouter's live `/api/v1/models` catalogue on 2026-12-02 for
zero-priced models that advertise `response_format` (which the planning step's
JSON mode needs), and then **calling each candidate** to see which actually
answered. `google/gemma-4-31b-it:free` was the first choice on paper — 262k
context, same capabilities — but every Gemma free endpoint was returning
`429 … temporarily rate-limited upstream`, so the default is a model observed
working rather than one that merely looked right. Override with
`OPENROUTER_MODEL`.

Free endpoints fluctuate, so if your chosen model starts returning 429s, either
pick another `:free` model or let provider fallback carry the run.

### Provider fallback

If more than one LLM key is present, the others become fallbacks, tried in the
order `groq → openrouter → gemini`. A fallback happens **only** for temporary
failures — rate limits, exhausted quotas, upstream 5xx. It never happens for a
rejected API key or a malformed request, because another provider would not fix
either, and hiding a bad key behind a second provider turns a fixable error
into a mystery. Each provider is tried at most once per call, so no loop is
possible. Every switch is written to the log as `PROVIDER_FALLBACK` and shown
in the UI.

**When a free quota runs out:** the provider returns a rate-limit error and the
agent moves to the next configured provider. If every provider is exhausted the
run fails with `AllProvidersFailed`, listing what each one reported. Free tiers
are genuinely small — Groq's is 8,000 tokens/minute and 200,000/day, and
OpenRouter's free models have their own daily caps — so a long batch can
exhaust them all.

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
| LLM | `LLMClient` interface + Groq, OpenRouter and Gemini adapters | provider choice is a config change, and tests inject a fake instead of patching an SDK |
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

## Checking your setup before a run

```bash
python check_ready.py
```

It confirms the keys load, prints the resolved provider and model and the
effective content budget, then makes one real Tavily search and one real LLM
call and reports the quota each provider still has. It is read-only apart from
those two calls.

---

## Batch experiments

`run_batch.py` pushes a file of questions through the same `ResearchAgent` the
UI uses — nothing is mocked — and writes one CSV row per run.

```bash
python run_batch.py questions.txt                      # the 25-question Phase 2 set
python run_batch.py questions.txt --out logs/my_batch.csv --delay 60
```

`questions.txt` holds `category | question` lines; `#` lines are comments.
Use `--delay` to stay inside a free tier's per-minute token limit — the Phase 2
batch used `--delay 60`.

## Analysing a batch

```bash
python analyse_logs.py --csv logs/phase2_batch.csv
```

It reads the CSV plus the matching JSONL logs and prints aggregate statistics:
success rate, duration mean/p95, tokens per run, fetch-failure causes, citation
mismatches and the share of retrieved sources that were never cited. The write-up
of the committed batch is in
[PHASE2_LOG_ANALYSIS.md](PHASE2_LOG_ANALYSIS.md), with the raw numbers in
`logs/phase2_batch.csv`.

---

## Testing

```bash
pytest -q          # the full mocked suite; needs no API keys
pytest -m live     # live tests; hit real Tavily + LLM APIs and spend credits
```

Current result (2026-12-03): **193 passed, 3 skipped** with no keys configured;
**196 passed** with real keys, when the three live tests also run.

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

---

## Further reading

| Document | What it covers |
|---|---|
| [ARCHITECTURE.md](ARCHITECTURE.md) | Design decisions and the alternatives rejected |
| [LOGGING.md](LOGGING.md) | Event catalogue and field reference |
| [PRIVACY.md](PRIVACY.md) | What each provider sees, what is stored, what is redacted |
| [VERIFICATION.md](VERIFICATION.md) | Unedited command output for every claim above |
| [FINAL_ENGINEERING_DOCUMENTATION.md](FINAL_ENGINEERING_DOCUMENTATION.md) | The engineering write-up, including the **coding-assistant disclosure** |
| [PHASE2_BUG_REPORT.md](PHASE2_BUG_REPORT.md) · [PHASE2_FEATURE_REPORT.md](PHASE2_FEATURE_REPORT.md) · [PHASE2_TEST_RESULTS.md](PHASE2_TEST_RESULTS.md) · [PHASE2_LOG_ANALYSIS.md](PHASE2_LOG_ANALYSIS.md) | Phase 2: the bug, the feature, the 25-run test set and its analysis |
| `logs/samples/` | Committed before/after logs: the Phase 1 bug, the Phase 2 fix, and the live OpenRouter / fallback / bad-key / truncation evidence |

**Coding-assistant disclosure.** Claude Code was used as a development
assistant on this project. The design constraints were mine, and every claim in
these documents was verified against real command output and real runs. The
full disclosure, including the mistakes it made that had to be caught, is
section I of
[FINAL_ENGINEERING_DOCUMENTATION.md](FINAL_ENGINEERING_DOCUMENTATION.md).
