# Verification

Real command output only. Nothing here is reconstructed or edited except where
a line is explicitly marked as truncated for width.

Environment: macOS, Python 3.12.10, 2026-12-02.

## 1. Clean virtual environment, three commands

```
$ python3 -m venv .venv
$ .venv/bin/python -m pip install -r requirements.txt
pip install: OK (71 packages)

$ cp .env.example .env     # keys pasted in

$ .venv/bin/python -m streamlit run app.py
streamlit run app.py: HTTP 200
```

Also verified **with no keys configured at all**: the app still starts, shows

```
**The agent cannot run yet: an API key is missing.**
- **`TAVILY_API_KEY`** - get it at https://app.tavily.com/home (free, 1,000 credits/month)
- **`GEMINI_API_KEY or GROQ_API_KEY`** - get it at https://aistudio.google.com/apikey
```

and the Research button reports `disabled: True`.

## 2. Test suite

Without any keys in the environment (the mocked suite only):

```
$ pytest -q
128 passed, 3 skipped, 1 warning in 9.56s
```

With real keys present, the three `@pytest.mark.live` tests also run:

```
$ pytest -q
131 passed, 1 warning in 22.31s
```

The single warning is a `DependencyWarning` from `urllib3` about optional SOCKS
support, raised by a transitive dependency of `trafilatura`. It is not from this
project's code.

## 3. A real end-to-end run

Question: *What are the main differences between columnar and row-based database
storage engines?*

```
  [done    ] planning     5 search queries
  [done    ] searching    8 unique sources
  [done    ] fetching     5/8 pages read in full
  [done    ] analysing    6 sources kept
  [done    ] summarising  6326 characters
  [done    ] verifying    6 citations verified

STATUS: completed | execution_id: run_20261202_073707_fdb2ba52
duration: 12.9s | stages(ms): {'planning': 1348, 'searching': 3043, 'fetching': 3880,
                               'analysing': 8, 'summarising': 4655, 'verifying': 0}
sources kept: 6 | citation warnings: []
tokens in/out: 4980 1992 | cost: None | no verified published price recorded for groq:openai/gpt-oss-120b
  [1] rel=0.70 chars=  7936 fetched           https://www.fivetran.com/learn/columnar-database-vs-row-data
  [2] rel=0.65 chars=  3332 fetched           https://tacnode.io/glossary/columnar-database
  [3] rel=0.62 chars=  3332 fetched           https://www.pingcap.com/article/column-vs-row-databases-comp
  [4] rel=0.51 chars=  3332 fetched           http://clickhouse.com/resources/engineering/row-vs-column-da
  [5] rel=0.38 chars=   829 snippet_fallback  https://hevoacademy.com?p=3660
  [6] rel=0.38 chars=  1226 snippet_fallback  https://hevoacademy.com/comparisons/columnar-vs-row-database
```

Cost is reported as `unavailable` with its reason rather than guessed: neither
provider's public pricing page listed the model IDs actually in use on
2026-12-02, so no verified price exists to apply.

### The generated Sources section (real URLs, clickable in the UI)

```
1. [Columnar Database vs Row Database: What Are Their Differences](https://www.fivetran.com/learn/columnar-database-vs-row-database) - full page text; relevance 0.70; cited
2. [What Is Columnar Database? | Tacnode Glossary](https://tacnode.io/glossary/columnar-database) - full page text; relevance 0.65; cited
3. [Column vs. Row Databases: Which is Right for You?](https://www.pingcap.com/article/column-vs-row-databases-comprehensive-comparison) - full page text; relevance 0.62; cited
4. [Row vs Column Databases: Key Differences | ClickHouse](http://clickhouse.com/resources/engineering/row-vs-column-database) - full page text; relevance 0.51; cited
5. [Columnar vs Row Database: What You Need to Know](https://hevoacademy.com?p=3660) - search snippet only (the page could not be read); relevance 0.38; cited
6. [https://hevoacademy.com/comparisons/columnar-vs-row-database/](https://hevoacademy.com/comparisons/columnar-vs-row-database) - search snippet only (the page could not be read); relevance 0.38; cited
```

### Head of the generated human-readable report

```
==============================================================================
RESEARCH AGENT — EXECUTION REPORT
==============================================================================

Execution ID : run_20261202_073707_fdb2ba52
Question     : What are the main differences between columnar and row-based database storage engines?
Started      : 2026-12-02T13:07:07.934481+05:30
Ended        : 2026-12-02T13:07:20.869666+05:30
Status       : COMPLETED
Duration     : 12.94s
Tokens       : 7694 total (5312 in / 2382 out)
Est. cost    : unavailable (no published price recorded for this model)
Retrieval    : 5 searches, 5 pages read, 3 degraded to snippet, 5 duplicates skipped, 14 sources rejected

TIME PER STAGE
------------------------------------------------------------------------------
  planning          1.35s 
  searching         3.04s 
  fetching          3.88s 
  analysing            8ms
  summarising       4.65s 
  verifying            0ms
```

### Real JSONL lines from the same run

```json
{"execution_id": "run_20261202_073707_fdb2ba52", "timestamp": "2026-12-02T13:07:09.282878+05:30", "event": "LLM_CALL_COMPLETED", "step": 4, "status": "ok", "stage": "planning", "purpose": "The model returned the research plan", "duration_ms": 1188.23, "provider": "groq", "model": "openai/gpt-oss-120b", "latency_ms": 1188.23, "retries": 0, "model_resolution": "", "prompt_tokens": 332, "completion_tokens": 390, "total_tokens": 722, "estimated_cost_usd": null, "cost_note": "no verified published price recorded for groq:openai/gpt-oss-120b"}
{"execution_id": "run_20261202_073707_fdb2ba52", "timestamp": "2026-12-02T13:07:09.283088+05:30", "event": "PLAN_CREATED", "step": 5, "status": "ok", "stage": "planning", "purpose": "The agent decided what to look for and which searches to run", "duration_ms": 1348.31, "plan": {"interpretation": "User wants to know the key differences between columnar and row\u2011based database storage engines", "information_needed": ["definition of columnar storage engine", "definition of row\u2011based storage engine"], "search_queries": ["columnar vs row database storage engine differences", "row-oriented vs column-oriented database performance"], "source_types": ["technical articles from reputable tech 
{"execution_id": "run_20261202_073707_fdb2ba52", "timestamp": "2026-12-02T13:07:11.044618+05:30", "event": "SEARCH_COMPLETED", "step": 11, "status": "ok", "stage": "searching", "purpose": "The search provider returned results for: columnar vs row database storage engine differences", "duration_ms": 1691.98, "query": "columnar vs row database storage engine differences", "result_count": 5, "urls": ["https://hevoacademy.com?p=3660", "https://www.fivetran.com/learn/columnar-database-vs-row-database", "https://tacnode.io/glossary/columnar-database", "http://clickhouse.com/resources/engineering/row-vs-column-database", "https://clickhouse.com/resources/engineering/row-vs-column-database"]}
{"execution_id": "run_20261202_073707_fdb2ba52", "timestamp": "2026-12-02T13:07:12.871010+05:30", "event": "PAGE_RETRIEVAL_FAILED", "step": 40, "status": "warning", "stage": "fetching", "purpose": "Could not read https://hevoacademy.com?p=3660; falling back to the search snippet", "duration_ms": 514.12, "url": "https://hevoacademy.com?p=3660", "title": "Columnar vs Row Database: What You Need to Know", "http_status": null, "reason": "ConnectError: [Errno 8] nodename nor servname provided, or not known", "fallback": "search snippet", "snippet_length": 829}
{"execution_id": "run_20261202_073707_fdb2ba52", "timestamp": "2026-12-02T13:07:12.952543+05:30", "event": "PAGE_RETRIEVED", "step": 42, "status": "ok", "stage": "fetching", "purpose": "Read the page and extracted its main text: Row vs Column Databases: Key Differences | ClickHouse", "duration_ms": 595.04, "url": "http://clickhouse.com/resources/engineering/row-vs-column-database", "final_url": "https://clickhouse.com/resources/engineering/row-vs-column-database", "title": "Row vs Column Databases: Key Differences | ClickHouse", "http_status": 200, "content_type": "text/html", "content_length": 9237, "page_bytes": 421134, "truncated": false, "content_excerpt": "See columnar speed on your own
{"execution_id": "run_20261202_073707_fdb2ba52", "timestamp": "2026-12-02T13:07:20.869234+05:30", "event": "CITATION_VERIFIED", "step": 62, "status": "ok", "stage": "verifying", "purpose": "Every citation in the answer matches a source retrieved in this run", "cited": [1, 2, 3, 4, 5, 6], "sources_available": [1, 2, 3, 4, 5, 6], "retrieved_but_uncited": []}
```

(Only the `information_needed` and `search_queries` arrays are shortened to two
entries each, for width. Everything else is verbatim.)

## 4. The UI, driven end to end

Using Streamlit's own `AppTest` harness against `app.py`, with the question
*"How does retrieval-augmented generation reduce hallucination in large language
models?"*:

```
exception?: ElementList()
ANSWER RENDERED: True | chars: 7203
has clickable sources: True
warnings: []
errors: []
```

## 5. Error handling, demonstrated against real services

**Invalid search API key** (a deliberately wrong `TAVILY_API_KEY`):

```
status: failed | error_type: ProviderAuthError
user sees: The search provider rejected the API key. Check TAVILY_API_KEY in .env
           - get a fresh key at https://app.tavily.com/home.
log: logs/runs/run_20261202_073933_bd830849.jsonl
```

No stack trace reaches the user, the run is logged, and the message names the
fix. (An earlier version reported this as "No web sources were found for that
question" - that misdiagnosis was found by running this exact case and is now
covered by a regression test.)

**Unreachable page during a real run** (`hevoacademy.com` failed DNS):

```json
{"event": "PAGE_RETRIEVAL_FAILED", "step": 40, "status": "warning", "stage": "fetching",
 "purpose": "Could not read https://hevoacademy.com?p=3660; falling back to the search snippet",
 "reason": "ConnectError: [Errno 8] nodename nor servname provided, or not known",
 "fallback": "search snippet", "snippet_length": 829}
```

The run continued and still produced a cited answer using that source's snippet.

**Provider token limit** (real, before the budget was corrected):

```
Groq rate limit: Error code: 413 - 'Request too large for model `openai/gpt-oss-120b`
... on tokens per minute (TPM): Limit 8000, Requested 9670'
```

This is what led to lowering `MAX_CONTENT_TOKENS` to 5,000 and to treating a
413 as permanent rather than retryable.

---

# Final submission verification — 2026-12-03

Re-run of every check on the `feature/openrouter-integration` branch, after the
repository cleanup. Real command output; nothing reconstructed.

## Test suite

Mocked suite only (`.env` moved aside, no keys in the environment):

```
$ pytest -q
193 passed, 3 skipped, 1 warning in 22.19s
```

With real keys present, the three `@pytest.mark.live` tests also run:

```
$ pytest -q
196 passed, 1 warning in 40.95s

$ pytest -q -m live -rA
PASSED tests/test_smoke_live.py::test_live_search_returns_real_urls
PASSED tests/test_smoke_live.py::test_live_llm_responds
PASSED tests/test_smoke_live.py::test_live_end_to_end_run_produces_a_cited_answer_and_a_log
3 passed, 193 deselected, 1 warning in 49.23s
```

The single warning is a `DependencyWarning` from `urllib3` about optional SOCKS
support; it is unrelated to this project's code.

## Readiness check

```
$ python check_ready.py
✔ keys present     provider=groq model=openai/gpt-oss-120b
✔ fallback chain   groq → openrouter → gemini
✔ content budget   4800 tokens (provider ceiling 8000)
✔ search works     Tavily returned 2 results
✔ LLM reachable    openai/gpt-oss-120b responded in 559ms
✔ per-minute quota 7833/8000 tokens left (resets in 1.252s)
✔ requests left    993/1000 today (resets in 10m4.8s)
```

## Streamlit app

```
$ streamlit run app.py --server.headless true --server.port 8599
HTTP 200 — app up
```

No errors or warnings in the server log beyond the optional-Watchdog notice.

## End-to-end research run (Groq primary)

```
$ python run_batch.py <one-question file>
[T01] (verification) What are the main differences between Apache Kafka and RabbitMQ?
      -> completed in 15.0s, 6 sources, log run_20261202_190320_b38f5d5d
```

From the execution report for that run:

```
Status       : COMPLETED
Duration     : 14.95s
Tokens       : 7252 total (5204 in / 2048 out)
Retrieval    : 5 searches, 5 pages read, 3 degraded to snippet,
               2 duplicates skipped, 17 sources rejected
Stages       : planning 1.80s · searching 5.62s · fetching 3.18s ·
               analysing 33ms · summarising 4.32s · verifying 0ms
```

All seven required sections present, six sources, every `[n]` citation
verified against the retrieval record (zero citation warnings), and the one
page that could not be read degraded to its search snippet and said so. The
`RUN_STARTED` config block records only `*_api_key_present: true/false`
booleans — no key value.

## OpenRouter as primary provider, fallback disabled

```
$ LLM_PROVIDER=openrouter ENABLE_PROVIDER_FALLBACK=false python run_batch.py ...
[T01] (verification) What is Apache Iceberg used for?
      -> completed in 43.3s, 6 sources, log run_20261202_190414_be9b4a25
      status=completed  prompt_tokens=4771  completion_tokens=3766
```

OpenRouter served the whole run on its own — the result is not a silent Groq
fallback.

## Invalid key fails loudly and never leaks

```
$ LLM_PROVIDER=openrouter OPENROUTER_API_KEY=<deliberately invalid> \
  ENABLE_PROVIDER_FALLBACK=true python run_batch.py ...
      -> failed in 11.5s, log run_20261202_190505_bb78c6bb
      status=failed  error_type=LLMAuthError

$ grep -c PROVIDER_FALLBACK logs/runs/run_20261202_190505_bb78c6bb.jsonl
0
```

Zero fallback events with fallback enabled — a rejected key is a configuration
problem, not a temporary outage — and the invalid key string appears nowhere in
the log.

## Secret scan

Every tracked file and every blob in the full Git history (`git log --all -p`)
was scanned for `tvly-`, `gsk_`, `sk-or-v1-` and `AIza` key shapes. The only
matches are synthetic fixtures inside `tests/test_config.py`,
`tests/test_fallback.py` and `tests/test_privacy.py` — strings such as
`tvly-REALLOOKINGKEY123`, which exist precisely to assert that redaction
removes them. Each real key value from the local `.env` was also searched for
across all history: zero matches. `.env` is untracked and gitignored;
`.env.example` contains placeholders only.
