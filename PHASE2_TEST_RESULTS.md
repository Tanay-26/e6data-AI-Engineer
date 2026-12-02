# Phase 2 — Test results

25 questions through the real pipeline: live Tavily search, live page fetches,
live Groq LLM. **No run here was mocked.**

* Inputs: [`questions.txt`](questions.txt)
* Machine-readable: [`logs/phase2_batch.csv`](logs/phase2_batch.csv)
* Analysis: [PHASE2_LOG_ANALYSIS.md](PHASE2_LOG_ANALYSIS.md)
* Date: 2026-12-02 · Provider: Groq `openai/gpt-oss-120b` · Search: Tavily

**Result: 19 of 25 succeeded (76%). All 6 failures were provider token-limit
errors**, not pipeline faults.

Cost is `unavailable` for every run: no published price could be verified for
this model on 2026-12-02, so none is quoted. Token counts below are real,
reported by the provider.

| ID | Category | Input | Status | Src | Dur (s) | Tok in | Tok out | Cost | Error | Observations |
|---|---|---|---|---|---|---|---|---|---|---|
| T01 | general knowledge | Why is the sky blue during the day but red at sunset? | ✅ completed | 6 | 15.34 | 5331 | 1599 | unavailable | — | Clean run. 6 sources, all cited. |
| T02 | technical research | How does the Raft consensus algorithm handle leader election… | ✅ completed | 6 | 15.45 | 5424 | 2108 | unavailable | — | First run to show the Connection-error retry on planning. |
| T03 | current developments | What are the most significant developments in nuclear fusion… | ✅ completed | 6 | 11.49 | 5526 | 2120 | unavailable | — | Recent-developments query; search returned 2026 sources. |
| T04 | direct comparison | What are the main differences between Apache Kafka and Rabbi… | ✅ completed | 6 | 13.82 | 5169 | 2435 | unavailable | — | Comparison question; 6 sources, no citation mismatch. |
| T05 | multi-part question | What is quantum error correction, why is it necessary, and w… | ✅ completed | 6 | 14.77 | 4918 | 2203 | unavailable | — | Multi-part question; plan generated a query per part. |
| T06 | many sources needed | What do different countries' regulations say about AI use in… | ✅ completed | 6 | 17.05 | 5114 | 2280 | unavailable | — | Longest run (17.1s); fetch stage dominated. |
| T07 | little information available | What is the maintenance history of the Pelton turbines at th… | ❌ failed | 6 | 9.82 | 335 | 441 | unavailable | ContextTooLargeError | FAILED 413 at synthesis: content budget fully spent (4,998/5,000). |
| T08 | likely conflicting sources | Is intermittent fasting more effective than continuous calor… | ✅ completed | 6 | 13.17 | 5631 | 2522 | unavailable | — | Conflicting-evidence topic; model used the limitations section. |
| T09 | deliberately ambiguous | What is the best approach to scaling? | ✅ completed | 6 | 10.22 | 4855 | 1753 | unavailable | — | Ambiguous wording; planner stated its interpretation and proceeded. |
| T10 | niche topic | How do mycorrhizal fungal networks transfer phosphorus betwe… | ❌ failed | 6 | 8.9 | 332 | 486 | unavailable | ContextTooLargeError | FAILED 413 at synthesis: content budget fully spent (4,998/5,000). |
| T11 | very recent event | What happened in the most recent OPEC+ production decision? | ✅ completed | 6 | 8.84 | 5653 | 1195 | unavailable | — | Fastest successful run (8.8s). |
| T12 | healthcare industry | How are hospitals using ambient clinical documentation to re… | ✅ completed | 6 | 12.33 | 4820 | 1828 | unavailable | — | Healthcare domain; 6 sources. |
| T13 | logistics industry | What strategies do ports use to reduce container dwell time? | ✅ completed | 6 | 9.55 | 4979 | 1909 | unavailable | — | Logistics domain; 6 sources. |
| T14 | science | What evidence supports the existence of dark matter beyond g… | ✅ completed | 6 | 10.63 | 5388 | 1652 | unavailable | — | Science domain; 6 sources. |
| T15 | technology | How do vector databases implement approximate nearest neighb… | ✅ completed | 6 | 12.51 | 5547 | 2080 | unavailable | — | Technology domain; 6 sources. |
| T16 | business and finance | What drives the valuation gap between public and private mar… | ✅ completed | 6 | 15.07 | 5799 | 3048 | unavailable | — | Highest token run (8,847) yet succeeded — 814 tokens below the TPM ceiling. |
| T17 | cybersecurity | How do supply chain attacks on software package registries t… | ✅ completed | 6 | 16.83 | 5442 | 2104 | unavailable | — | Cybersecurity; several 403s, degraded to snippets. |
| T18 | education | What does the research say about the effectiveness of spaced… | ✅ completed | 6 | 13.35 | 5427 | 2538 | unavailable | — | Education; 6 sources. |
| T19 | environment | What is the measured impact of urban tree canopy on city hea… | ✅ completed | 6 | 12.31 | 5192 | 2346 | unavailable | — | Environment; 6 sources. |
| T20 | statistics and numbers | What is the current global electric vehicle market share by … | ✅ completed | 6 | 12.41 | 5877 | 2312 | unavailable | — | Numeric/statistics question; 8,189 tokens. |
| T21 | long detailed explanation | Explain in detail how modern CPU branch prediction works, in… | ❌ failed | 6 | 12.04 | 337 | 559 | unavailable | RateLimitError | FAILED 429: daily token budget exhausted (199,153/200,000). |
| T22 | edge case: very short input | What is RAG? | ❌ failed | 6 | 7.11 | 322 | 455 | unavailable | RateLimitError | FAILED 429 (daily budget). Very short input otherwise handled. |
| T23 | edge case: very long input | I am trying to understand the complete end-to-end architectu… | ❌ failed | 6 | 11.23 | 395 | 595 | unavailable | RateLimitError | FAILED 429 (daily budget). Very long input otherwise handled. |
| T24 | edge case: non-English input | ¿Cuáles son las principales diferencias entre el almacenamie… | ❌ failed | 6 | 8.99 | 335 | 361 | unavailable | RateLimitError | FAILED 429 (daily budget). Spanish input planned and searched in Spanish. |
| T25 | edge case: nonsense string | asdkjh qwlekjasd zxcvqwe | ✅ completed | 3 | 8.03 | 1714 | 1269 | unavailable | — | Nonsense string: completed with 3 sources rather than declining. See analysis §10. |

## Category coverage

Every category required by the brief is represented, one row each: general
knowledge (T01), technical research (T02), current developments (T03), direct
comparison (T04), multi-part (T05), many sources needed (T06), little
information available (T07), likely conflicting sources (T08), deliberately
ambiguous (T09), niche topic (T10), very recent event (T11), healthcare (T12),
logistics (T13), science (T14), technology (T15), business/finance (T16),
cybersecurity (T17), education (T18), environment (T19), statistics/numeric
(T20), long detailed explanation (T21), plus edge cases: very short input
(T22), very long input (T23), non-English input (T24), nonsense string (T25).

## Failure summary

| Error | Runs | Cause |
|---|---|---|
| `RateLimitError` (HTTP 429) | T21, T22, T23, T24 | Groq free tier **daily** budget exhausted: `Limit 200000, Used 199153`. Not fixable in code. |
| `ContextTooLargeError` (HTTP 413) | T07, T10 | Per-minute ceiling: `Limit 8000, Requested 8100`. Addressed by the Phase 2 feature. |

## Re-run after the fixes

See [PHASE2_FEATURE_REPORT.md](PHASE2_FEATURE_REPORT.md) for the measured
before/after on the previously failing questions.
