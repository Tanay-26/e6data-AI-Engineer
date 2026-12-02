"""Event-name constants and the shape of a log event.

Every line in a run's JSONL file is one event. These names are the stable
vocabulary used by the reporter, the log viewer and the Phase 2 analysis.
"""

from __future__ import annotations

from typing import Final

RUN_STARTED: Final = "RUN_STARTED"
INPUT_RECEIVED: Final = "INPUT_RECEIVED"
INPUT_REJECTED: Final = "INPUT_REJECTED"
PLAN_CREATED: Final = "PLAN_CREATED"
SEARCH_STARTED: Final = "SEARCH_STARTED"
SEARCH_COMPLETED: Final = "SEARCH_COMPLETED"
SEARCH_FAILED: Final = "SEARCH_FAILED"
DUPLICATE_DETECTED: Final = "DUPLICATE_DETECTED"
SOURCE_REJECTED: Final = "SOURCE_REJECTED"
PAGE_RETRIEVAL_STARTED: Final = "PAGE_RETRIEVAL_STARTED"
PAGE_RETRIEVED: Final = "PAGE_RETRIEVED"
PAGE_RETRIEVAL_FAILED: Final = "PAGE_RETRIEVAL_FAILED"
CONTENT_PROCESSED: Final = "CONTENT_PROCESSED"
LLM_CALL_STARTED: Final = "LLM_CALL_STARTED"
LLM_CALL_COMPLETED: Final = "LLM_CALL_COMPLETED"
LLM_CALL_FAILED: Final = "LLM_CALL_FAILED"
LLM_RETRY: Final = "LLM_RETRY"
RATE_LIMIT_HIT: Final = "RATE_LIMIT_HIT"
CITATION_VERIFIED: Final = "CITATION_VERIFIED"
CITATION_MISMATCH: Final = "CITATION_MISMATCH"
SUMMARY_GENERATED: Final = "SUMMARY_GENERATED"
CONTEXT_REDUCED: Final = "CONTEXT_REDUCED"
PROVIDER_FALLBACK: Final = "PROVIDER_FALLBACK"
RUN_COMPLETED: Final = "RUN_COMPLETED"
RUN_FAILED: Final = "RUN_FAILED"

#: Every event name the agent is allowed to emit.
ALL_EVENTS: Final[frozenset[str]] = frozenset(
    {
        RUN_STARTED, INPUT_RECEIVED, INPUT_REJECTED, PLAN_CREATED,
        SEARCH_STARTED, SEARCH_COMPLETED, SEARCH_FAILED, DUPLICATE_DETECTED,
        SOURCE_REJECTED, PAGE_RETRIEVAL_STARTED, PAGE_RETRIEVED,
        PAGE_RETRIEVAL_FAILED, CONTENT_PROCESSED, LLM_CALL_STARTED,
        LLM_CALL_COMPLETED, LLM_CALL_FAILED, LLM_RETRY, RATE_LIMIT_HIT,
        CITATION_VERIFIED, CITATION_MISMATCH, SUMMARY_GENERATED,
        CONTEXT_REDUCED, PROVIDER_FALLBACK, RUN_COMPLETED, RUN_FAILED,
    }
)

#: Fields present on every event.
REQUIRED_FIELDS: Final[tuple[str, ...]] = (
    "execution_id", "timestamp", "event", "step", "status",
)

#: Statuses an event may carry.
STATUS_OK: Final = "ok"
STATUS_FAILED: Final = "failed"
STATUS_WARNING: Final = "warning"
STATUS_INFO: Final = "info"

#: Pipeline stages, in order, as shown in the UI and the report.
STAGES: Final[tuple[str, ...]] = (
    "planning", "searching", "fetching", "analysing", "summarising", "verifying",
)

#: Plain-English description of each event, used by the human-readable report
#: so that a reader never has to open the source code.
EVENT_DESCRIPTIONS: Final[dict[str, str]] = {
    RUN_STARTED: "The agent started a new research run.",
    INPUT_RECEIVED: "The user's question was accepted.",
    INPUT_REJECTED: "The user's question was rejected by validation.",
    PLAN_CREATED: "The agent decided what to look for and which searches to run.",
    SEARCH_STARTED: "A web search was sent to the search provider.",
    SEARCH_COMPLETED: "The search provider returned results.",
    SEARCH_FAILED: "A web search failed.",
    DUPLICATE_DETECTED: "A result was discarded because the agent already had it.",
    SOURCE_REJECTED: "A source was dropped, with the reason recorded.",
    PAGE_RETRIEVAL_STARTED: "The agent began downloading a web page.",
    PAGE_RETRIEVED: "A web page was downloaded and its main text extracted.",
    PAGE_RETRIEVAL_FAILED: "A web page could not be downloaded or read.",
    CONTENT_PROCESSED: "Retrieved text was scored, trimmed and budgeted for the model.",
    LLM_CALL_STARTED: "A request was sent to the language model.",
    LLM_CALL_COMPLETED: "The language model replied.",
    LLM_CALL_FAILED: "The language model call failed.",
    LLM_RETRY: "A failed language-model call is being retried.",
    RATE_LIMIT_HIT: "A provider reported that we are sending requests too quickly.",
    CITATION_VERIFIED: "Every citation in the answer was matched to a real retrieved source.",
    CITATION_MISMATCH: "A citation did not match any source retrieved in this run.",
    SUMMARY_GENERATED: "The final structured summary was produced.",
    CONTEXT_REDUCED: "The prompt was too large for the provider, so the agent shortened the retrieved content and tried again.",
    PROVIDER_FALLBACK: "One model provider was temporarily unavailable, so the agent switched to the next configured provider.",
    RUN_COMPLETED: "The run finished successfully.",
    RUN_FAILED: "The run ended with an error.",
}
