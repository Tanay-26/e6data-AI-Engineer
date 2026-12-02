# Logging

The requirement is literal: *every run must write a log a stranger could
follow.* This document is the reference for what that log contains.

Every run produces two files in `logs/runs/`:

| File | Audience | Content |
|---|---|---|
| `<execution_id>.jsonl` | machines | one JSON object per line, one per event |
| `<execution_id>.md` | humans | numbered, timed, plain-English trace |

The execution ID is `run_YYYYMMDD_HHMMSS_<8 hex>` — sortable by time, unique
per run.

## Fields on every event

| Field | Type | Meaning |
|---|---|---|
| `execution_id` | string | which run this belongs to |
| `timestamp` | ISO-8601 with timezone | when it happened |
| `event` | string | one of the names below |
| `step` | int | monotonic, unique within a run, allocated under a lock |
| `status` | `ok` / `failed` / `warning` / `info` | outcome |
| `purpose` | string | why this step happened, in plain English |
| `stage` | string | `planning`/`searching`/`fetching`/`analysing`/`summarising`/`verifying` (where applicable) |
| `duration_ms` | float | how long it took (where applicable) |

Event-specific fields are added on top; see the catalogue.

## Event catalogue

| Event | When | Key extra fields |
|---|---|---|
| `RUN_STARTED` | A run begins | `question`, `config` (secret-free), `agent_version` |
| `INPUT_RECEIVED` | Validation passed | `question`, `question_length` |
| `INPUT_REJECTED` | Validation failed | `reason`, `user_message`, `question_length` |
| `PLAN_CREATED` | The plan is ready | `plan` (verbatim, incl. `origin`), `query_count` |
| `SEARCH_STARTED` | A query is sent | `query`, `provider`, `max_results` |
| `SEARCH_COMPLETED` | Results returned | `query`, `result_count`, `urls`, `duration_ms` |
| `SEARCH_FAILED` | A query failed | `query`, `error_type`, `error`, `attempt` |
| `DUPLICATE_DETECTED` | A result was already held | `url`, `reason`, `from_query` |
| `SOURCE_REJECTED` | A source was dropped | `url`, `relevance`, `threshold`, `reason` |
| `PAGE_RETRIEVAL_STARTED` | A fetch begins | `url`, `timeout_seconds` |
| `PAGE_RETRIEVED` | A page was read | `http_status`, `content_type`, `content_length`, `page_bytes`, `content_excerpt` |
| `PAGE_RETRIEVAL_FAILED` | A fetch failed or degraded | `reason`, `http_status`, `fallback`, `snippet_length` |
| `CONTENT_PROCESSED` | Scoring/budgeting done, or a trim happened | `sources_in`, `sources_kept`, `estimated_content_tokens`, `token_budget`, `dropped_chars` |
| `LLM_CALL_STARTED` | A model request is sent | `provider`, `model`, `prompt_chars`, `sources_in_prompt` |
| `LLM_CALL_COMPLETED` | The model replied | `provider`, `model`, `latency_ms`, `retries`, `prompt_tokens`, `completion_tokens`, `total_tokens`, `estimated_cost_usd`, `cost_note` — or `usage: "unavailable"` |
| `LLM_CALL_FAILED` | The model call failed | `error_type`, `error`, `retries` |
| `LLM_RETRY` | A retry is scheduled | `attempt`, `retry_in_seconds`, `error` |
| `RATE_LIMIT_HIT` | A provider returned 429 | `attempt`, `retry_in_seconds`, `error` |
| `CITATION_VERIFIED` | All `[n]` markers check out | `cited`, `sources_available`, `retrieved_but_uncited` |
| `CITATION_MISMATCH` | A `[n]` has no matching source | `invalid_citations`, `cited`, `sources_available` |
| `SUMMARY_GENERATED` | The answer is assembled | `answer_chars`, `sources_listed`, `citations_valid`, `citations_invalid` |
| `RUN_COMPLETED` | Success | `total_duration_ms`, `sources_used`, `final_answer`, `stage_ms` |
| `RUN_FAILED` | Failure | `total_duration_ms`, `error_type`, `error`, `user_message`, `stage_ms` |

## Never recorded

API keys, any `*_KEY`/`*_TOKEN`/`*_SECRET` value, auth headers, and raw page
HTML. Content is stored as a length plus a bounded 500-character excerpt. See
[PRIVACY.md](PRIVACY.md) and `tests/test_privacy.py`.

## Example JSONL lines

Real lines, from the runs recorded in [VERIFICATION.md](VERIFICATION.md). See
that file for complete, unedited traces.

## Reading a log

```bash
python view_logs.py                     # list runs: id, status, duration, sources, tokens
python view_logs.py --failed            # only failures
python view_logs.py <execution_id>      # the full readable report
```

## Debugging a failed run

1. `python view_logs.py --failed` — find the run.
2. `python view_logs.py <execution_id>` — read the trace top to bottom. The last
   event before `RUN_FAILED` is where it broke, and `RUN_FAILED` carries
   `error_type`, `error` and the per-stage timings up to that point.
3. Work backwards with these questions:
   * **Bad answer?** Read `PLAN_CREATED` first. Check `plan.origin`: if it is
     `heuristic_fallback`, the model's plan was unusable and the queries are
     generic — look for the preceding `LLM_CALL_FAILED` and its `reason`.
   * **Too few sources?** Count `DUPLICATE_DETECTED` and `SOURCE_REJECTED`.
     Each carries the reason and, for rejections, the relevance score against
     the threshold.
   * **Thin evidence?** Count `PAGE_RETRIEVAL_FAILED`. The `reason` field
     distinguishes a 403, a timeout, a non-HTML content type and an empty
     extraction — different problems with different fixes.
   * **Answer cites something odd?** Look for `CITATION_MISMATCH`, which lists
     the invalid numbers against the sources that were actually available.
   * **Slow run?** The `TIME PER STAGE` block at the top of the report shows
     where the time went without reading the trace.
   * **Truncated evidence?** A `CONTENT_PROCESSED` event with `dropped_chars`
     means the token budget cut a source short.
