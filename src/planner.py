"""Input validation and research planning.

The planner turns one free-text question into a checkable plan: what needs to
be found, 3-5 concrete search queries, which source types matter, and how the
results will be used. The LLM is asked for JSON, but its answer is never
trusted: parsing falls back through a repair pass to a deterministic heuristic
so a garbled model reply degrades the plan instead of failing the run.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

from .errors import ContextTooLargeError, InputValidationError, LLMError, RateLimitError
from .llm.base import LLMClient, LLMResponse
from .logging_system import events as E
from .logging_system.logger import ExecutionLogger
from .utils import retry_async, strip_control_chars

MIN_QUESTION_CHARS = 5
MAX_QUESTION_CHARS = 500

PLANNER_SYSTEM_PROMPT = """\
You are the planning step of a web research agent.

Given a user's research question, produce a plan for answering it from public
web sources. Reply with JSON only, matching exactly this schema:

{
  "interpretation": "one sentence restating what the user wants to know",
  "information_needed": ["the specific facts that must be found", "..."],
  "search_queries": ["3 to 5 concrete web search queries", "..."],
  "source_types": ["the kinds of source that would be authoritative here"],
  "how_results_will_be_used": "one sentence on how the findings answer the question"
}

Rules:
- Search queries must be keyword-style queries a search engine handles well,
  not restatements of the question. Make them cover different angles.
- If the question has several parts, cover each part with at least one query.
- If the question is ambiguous, say so in "interpretation" and plan queries
  for the most likely reading.
- Output JSON only. No markdown fences, no commentary.
"""


@dataclass(slots=True)
class ResearchPlan:
    """The plan for one run."""

    interpretation: str
    information_needed: list[str]
    search_queries: list[str]
    source_types: list[str] = field(default_factory=list)
    how_results_will_be_used: str = ""
    #: "llm", "repaired_json" or "heuristic_fallback" — recorded in the log.
    origin: str = "llm"

    def as_dict(self) -> dict[str, object]:
        return {
            "interpretation": self.interpretation,
            "information_needed": self.information_needed,
            "search_queries": self.search_queries,
            "source_types": self.source_types,
            "how_results_will_be_used": self.how_results_will_be_used,
            "origin": self.origin,
        }


# --------------------------------------------------------------- validation
def validate_question(raw: str | None) -> str:
    """Return a cleaned question or raise ``InputValidationError``.

    Rejects empty/whitespace-only input and anything outside the length bounds;
    strips control characters and collapses runs of whitespace.
    """
    if raw is None:
        raise InputValidationError("question is None", user_message="Please enter a question.")
    cleaned = strip_control_chars(raw).strip()
    cleaned = re.sub(r"\s+", " ", cleaned)
    if not cleaned:
        raise InputValidationError(
            "question is empty or whitespace only",
            user_message="Please enter a question — the box is empty.",
        )
    if len(cleaned) < MIN_QUESTION_CHARS:
        raise InputValidationError(
            f"question too short ({len(cleaned)} chars)",
            user_message=f"That question is too short. Please use at least {MIN_QUESTION_CHARS} characters.",
        )
    if len(cleaned) > MAX_QUESTION_CHARS:
        raise InputValidationError(
            f"question too long ({len(cleaned)} chars)",
            user_message=(
                f"That question is {len(cleaned)} characters; the limit is "
                f"{MAX_QUESTION_CHARS}. Please shorten it."
            ),
        )
    return cleaned


# ------------------------------------------------------------- JSON parsing
def extract_json_object(text: str) -> dict[str, object] | None:
    """Best-effort extraction of one JSON object from a model reply.

    Handles the three things models actually do wrong here: wrapping JSON in
    markdown fences, prefixing prose, and emitting trailing commas.
    """
    if not text:
        return None
    candidate = text.strip()
    fence = re.search(r"```(?:json)?\s*(.+?)```", candidate, re.DOTALL)
    if fence:
        candidate = fence.group(1).strip()
    try:
        parsed = json.loads(candidate)
        return parsed if isinstance(parsed, dict) else None
    except json.JSONDecodeError:
        pass
    start = candidate.find("{")
    end = candidate.rfind("}")
    if start == -1 or end <= start:
        return None
    snippet = candidate[start : end + 1]
    for attempt in (snippet, re.sub(r",(\s*[}\]])", r"\1", snippet)):
        try:
            parsed = json.loads(attempt)
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            continue
    return None


def _as_str_list(value: object, limit: int) -> list[str]:
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list):
        return []
    out: list[str] = []
    for item in value:
        if isinstance(item, str) and item.strip():
            out.append(item.strip())
        if len(out) >= limit:
            break
    return out


# ------------------------------------------------------------- heuristics
_STOPWORDS = {
    "what", "which", "who", "whom", "whose", "when", "where", "why", "how",
    "is", "are", "was", "were", "be", "been", "being", "do", "does", "did",
    "the", "a", "an", "of", "in", "on", "for", "to", "and", "or", "with",
    "about", "into", "from", "that", "this", "these", "those", "it", "its",
    "can", "could", "should", "would", "will", "shall", "may", "might",
    "me", "my", "i", "you", "your", "please", "tell", "explain",
}


def heuristic_queries(question: str, max_queries: int = 4) -> list[str]:
    """Deterministic query generation, used when the LLM plan is unusable."""
    cleaned = re.sub(r"[^\w\s\-]", " ", question).strip()
    words = [w for w in cleaned.split() if w]
    keywords = [w for w in words if w.lower() not in _STOPWORDS]
    core = " ".join(keywords) if keywords else cleaned

    queries = [question.strip()]
    if core and core.lower() != question.strip().lower():
        queries.append(core)
    queries.append(f"{core} explained" if core else f"{question} explained")
    queries.append(f"{core} 2026 latest" if core else f"{question} latest")
    # Split multi-part questions on conjunctions so each part gets a query.
    for part in re.split(r"\band\b|;|\?", question):
        part = part.strip()
        if len(part.split()) >= 3 and part.lower() != question.strip().lower():
            queries.append(part)

    seen: set[str] = set()
    unique: list[str] = []
    for query in queries:
        key = query.lower().strip()
        if key and key not in seen:
            seen.add(key)
            unique.append(query.strip())
    return unique[:max_queries]


def heuristic_plan(question: str, max_queries: int = 4) -> ResearchPlan:
    """A usable plan built without the model."""
    return ResearchPlan(
        interpretation=f"Answer the question as asked: {question}",
        information_needed=[
            "Facts that directly answer the question",
            "Supporting detail and context from independent sources",
        ],
        search_queries=heuristic_queries(question, max_queries),
        source_types=["reference sites", "news", "official documentation"],
        how_results_will_be_used=(
            "Findings from each source are compared and cited in the summary."
        ),
        origin="heuristic_fallback",
    )


# ------------------------------------------------------------------ planner
async def create_plan(
    question: str,
    llm: LLMClient,
    *,
    max_queries: int = 5,
    logger: ExecutionLogger | None = None,
) -> tuple[ResearchPlan, LLMResponse | None, str | None]:
    """Build a research plan.

    Returns ``(plan, llm_response, failure_reason)``. ``llm_response`` is None
    and ``failure_reason`` is set when the heuristic fallback was used, so the
    caller can log exactly why.

    The call is retried on transient failures with the same bounded backoff the
    synthesis step uses. Free-tier providers enforce per-minute limits, and
    without a retry here a single 429 on the *first* call ends a run that would
    have succeeded seconds later.
    """

    async def call() -> LLMResponse:
        if logger is not None:
            logger.log(
                E.LLM_CALL_STARTED,
                stage="planning",
                purpose="Ask the model to turn the question into a research plan",
                provider=llm.provider,
                model=llm.model,
            )
        return await llm.complete(
            system=PLANNER_SYSTEM_PROMPT,
            user=f"Research question: {question}",
            temperature=0.3,
            max_output_tokens=1024,
            json_mode=True,
        )

    def on_retry(attempt: int, exc: BaseException, delay: float) -> None:
        if logger is not None:
            logger.log(
                E.RATE_LIMIT_HIT if isinstance(exc, RateLimitError) else E.LLM_RETRY,
                stage="planning",
                status=E.STATUS_WARNING,
                purpose=f"Planning attempt {attempt} failed; retrying in {delay:.1f}s",
                provider=llm.provider,
                model=llm.model,
                attempt=attempt,
                retry_in_seconds=round(delay, 2),
                error=str(exc),
            )

    try:
        response = await retry_async(
            call,
            attempts=3,
            retry_on=(LLMError, RateLimitError),
            should_retry=lambda exc: not isinstance(exc, ContextTooLargeError),
            retry_after_of=lambda exc: getattr(exc, "retry_after", None),
            on_retry=on_retry,
        )
    except (LLMError, RateLimitError) as exc:
        return heuristic_plan(question, max_queries), None, f"llm_call_failed: {exc}"

    parsed = extract_json_object(response.text)
    if parsed is None:
        plan = heuristic_plan(question, max_queries)
        return plan, response, "llm_returned_unparseable_json"

    queries = _as_str_list(parsed.get("search_queries"), max_queries)
    if not queries:
        plan = heuristic_plan(question, max_queries)
        return plan, response, "llm_plan_contained_no_search_queries"

    plan = ResearchPlan(
        interpretation=str(parsed.get("interpretation") or question).strip(),
        information_needed=_as_str_list(parsed.get("information_needed"), 10)
        or ["Facts that directly answer the question"],
        search_queries=queries,
        source_types=_as_str_list(parsed.get("source_types"), 8),
        how_results_will_be_used=str(parsed.get("how_results_will_be_used") or "").strip(),
        origin="llm",
    )
    return plan, response, None
