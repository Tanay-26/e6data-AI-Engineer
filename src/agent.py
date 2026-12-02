"""The orchestrator: input -> plan -> search -> fetch -> process -> summarise -> verify.

This module owns the ordering and the logging of a run. Stages are strictly
sequential because each one consumes the previous one's output; the
parallelism lives *inside* the search and fetch stages.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .config import Config
from .errors import AgentError, DeadlineExceeded, InputValidationError
from .fetcher import FetchedSource, fetch_all
from .llm import FallbackLLMClient, build_llm_client
from .llm.base import LLMClient
from .logging_system import events as E
from .logging_system.logger import ExecutionLogger
from .logging_system.reporter import write_report
from .planner import ResearchPlan, create_plan, validate_question
from .processor import ProcessedSource, process_sources
from .search import SearchBackend, SearchResult, TavilyBackend, search_all
from .summarizer import SummaryResult, summarise

#: Called as ``progress(stage, status, detail)`` so the UI can show live stages.
ProgressCallback = Callable[[str, str, str], None]


@dataclass(slots=True)
class RunResult:
    """Everything one run produced, for the UI and the batch runner."""

    execution_id: str
    question: str
    status: str                      # "completed" | "failed"
    answer: str = ""
    plan: ResearchPlan | None = None
    sources: list[ProcessedSource] = field(default_factory=list)
    fetched: list[FetchedSource] = field(default_factory=list)
    summary: SummaryResult | None = None
    error: str = ""
    error_type: str = ""
    duration_ms: float = 0.0
    stage_ms: dict[str, float] = field(default_factory=dict)
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    total_tokens: int | None = None
    estimated_cost_usd: float | None = None
    cost_note: str = ""
    log_path: Path | None = None
    report_path: Path | None = None
    citation_warnings: list[int] = field(default_factory=list)
    #: 1.0 when the prompt was sent as built; <1.0 when the provider rejected it
    #: as too large and the agent shortened the content and retried.
    context_scale: float = 1.0
    content_tokens_sent: int = 0
    #: The provider that actually served the synthesis call.
    answer_truncated: bool = False
    missing_sections: list[str] = field(default_factory=list)
    provider_used: str = ""
    model_used: str = ""
    #: Providers skipped because they were temporarily unavailable.
    fallback_from: list[str] = field(default_factory=list)


class ResearchAgent:
    """Runs one research question end to end and logs every step."""

    def __init__(
        self,
        config: Config,
        *,
        llm: LLMClient | None = None,
        search_backend: SearchBackend | None = None,
    ) -> None:
        self.config = config
        self._llm = llm
        self._search = search_backend
        # Clients supplied by the caller (tests) are used as-is and never
        # rebuilt; only lazily-built ones are owned by this agent.
        self._llm_injected = llm is not None
        self._search_injected = search_backend is not None
        #: The event loop the lazily-built clients belong to. See below.
        self._client_loop_id: int | None = None

    # ------------------------------------------------------------- resources
    def _ensure_clients_match_loop(self) -> None:
        """Discard lazily-built HTTP clients that belong to a dead event loop.

        ``run_sync`` calls ``asyncio.run()``, which creates and then closes a
        fresh event loop for every run. The provider SDKs wrap an
        ``httpx.AsyncClient`` whose connection pool keeps sockets bound to the
        loop that opened them, so reusing one cached client across runs makes
        the first call of every later run fail with "Connection error". It then
        succeeds on retry, which hides the fault behind a wasted round trip and
        a wasted retry on every run after the first.

        Caching per loop keeps connection reuse *within* a run, where it pays,
        and drops the clients between runs, where it cannot work.
        """
        try:
            loop_id = id(asyncio.get_running_loop())
        except RuntimeError:          # not inside a loop: nothing to protect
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

    def _llm_client(self, logger: "ExecutionLogger | None" = None) -> LLMClient:
        if self._llm is None:
            self._llm = build_llm_client(self.config)
        if logger is not None:
            self._attach_fallback_logging(self._llm, logger)
        return self._llm

    @staticmethod
    def _attach_fallback_logging(client: LLMClient, logger: "ExecutionLogger") -> None:
        """Record every provider switch in this run's log."""
        if not isinstance(client, FallbackLLMClient):
            return

        def record(info: dict[str, Any]) -> None:
            logger.log(
                E.PROVIDER_FALLBACK,
                status=E.STATUS_WARNING,
                purpose=(
                    f"{info['from_provider']} was temporarily unavailable; "
                    f"switching to {info['to_provider']}"
                ),
                from_provider=info["from_provider"],
                from_model=info["from_model"],
                to_provider=info["to_provider"],
                to_model=info["to_model"],
                reason=info["reason"],
                error=info["error"],
                attempt=info["attempt"],
            )

        client.on_fallback = record

    def _search_backend(self) -> SearchBackend:
        if self._search is None:
            self._search = TavilyBackend(self.config.tavily_api_key)
        return self._search

    # -------------------------------------------------------------------- run
    async def run(
        self,
        question: str,
        *,
        progress: ProgressCallback | None = None,
    ) -> RunResult:
        """Execute one research run. Never raises; failures come back in ``RunResult``."""
        config = self.config
        self._ensure_clients_match_loop()
        logger = ExecutionLogger(runs_dir=config.runs_dir)
        started = time.perf_counter()
        stage_ms: dict[str, float] = {}
        result = RunResult(
            execution_id=logger.execution_id,
            question=question,
            status="failed",
            log_path=logger.path,
        )

        def notify(stage: str, status: str, detail: str = "") -> None:
            if progress is not None:
                progress(stage, status, detail)

        def mark(stage: str, start: float) -> None:
            stage_ms[stage] = stage_ms.get(stage, 0.0) + (time.perf_counter() - start) * 1000

        logger.log(
            E.RUN_STARTED,
            purpose="A new research run was started",
            question=question,
            config=config.describe(),
            agent_version="1.0-phase1",
        )

        try:
            # --- validation -------------------------------------------------
            try:
                cleaned = validate_question(question)
            except InputValidationError as exc:
                logger.log(
                    E.INPUT_REJECTED,
                    status=E.STATUS_FAILED,
                    purpose="The question failed validation and was not researched",
                    question_excerpt=(question or "")[:120],
                    question_length=len(question or ""),
                    reason=str(exc),
                    user_message=exc.user_message,
                )
                raise
            result.question = cleaned
            logger.log(
                E.INPUT_RECEIVED,
                purpose="The question passed validation",
                question=cleaned,
                question_length=len(cleaned),
            )
            config.require_runnable()

            deadline = time.perf_counter() + config.pipeline_deadline_seconds

            def check_deadline(stage: str) -> None:
                if time.perf_counter() > deadline:
                    raise DeadlineExceeded(
                        f"pipeline deadline of {config.pipeline_deadline_seconds}s "
                        f"exceeded before {stage}"
                    )

            # --- planning ---------------------------------------------------
            notify("planning", "running", "Deciding what to search for")
            stage_start = time.perf_counter()
            # The pipeline deadline must cover the LLM stages, not just the
            # fetches. A Gemini synthesis call was observed hanging for 16
            # minutes with no response on 2026-12-02; without this the run
            # never ends and the UI spins forever.
            try:
                plan, plan_response, plan_failure = await asyncio.wait_for(
                    create_plan(
                        cleaned, self._llm_client(logger),
                        max_queries=config.max_queries, logger=logger,
                    ),
                    timeout=max(5.0, deadline - time.perf_counter()),
                )
            except asyncio.TimeoutError as exc:
                raise DeadlineExceeded(
                    "planning exceeded the pipeline deadline "
                    f"({config.pipeline_deadline_seconds}s)",
                    user_message=(
                        f"The model did not respond within "
                        f"{config.pipeline_deadline_seconds:.0f}s while planning the "
                        f"research. Try again, or switch LLM_PROVIDER in .env."
                    ),
                ) from exc
            if plan_response is not None:
                logger.log(
                    E.LLM_CALL_COMPLETED,
                    stage="planning",
                    purpose="The model returned the research plan",
                    provider=plan_response.provider,
                    model=plan_response.model,
                    latency_ms=round(plan_response.latency_ms, 2),
                    duration_ms=plan_response.latency_ms,
                    retries=plan_response.retries,
                    model_resolution=plan_response.raw_meta.get("model_resolution", ""),
                    **plan_response.usage_dict(),
                )
            if plan_failure:
                logger.log(
                    E.LLM_CALL_FAILED,
                    stage="planning",
                    status=E.STATUS_WARNING,
                    purpose="Planning fell back to deterministic queries",
                    reason=plan_failure,
                    fallback="heuristic query generation",
                )
            logger.log(
                E.PLAN_CREATED,
                stage="planning",
                purpose="The agent decided what to look for and which searches to run",
                duration_ms=(time.perf_counter() - stage_start) * 1000,
                plan=plan.as_dict(),
                query_count=len(plan.search_queries),
            )
            mark("planning", stage_start)
            result.plan = plan
            notify("planning", "done", f"{len(plan.search_queries)} search queries")

            # --- search -----------------------------------------------------
            check_deadline("search")
            notify("searching", "running", f"Running {len(plan.search_queries)} searches")
            stage_start = time.perf_counter()
            results: list[SearchResult] = await search_all(
                plan.search_queries,
                self._search_backend(),
                logger,
                max_results_per_query=config.max_results_per_query,
                max_sources_total=config.max_sources_total,
            )
            mark("searching", stage_start)
            notify("searching", "done", f"{len(results)} unique sources")

            # --- fetch ------------------------------------------------------
            check_deadline("page retrieval")
            notify("fetching", "running", f"Reading {len(results)} pages")
            stage_start = time.perf_counter()
            remaining = max(5.0, deadline - time.perf_counter())
            try:
                fetched = await asyncio.wait_for(
                    fetch_all(
                        results,
                        logger,
                        concurrency=config.fetch_concurrency,
                        timeout=config.fetch_timeout_seconds,
                    ),
                    timeout=remaining,
                )
            except asyncio.TimeoutError as exc:
                raise DeadlineExceeded("page retrieval exceeded the pipeline deadline") from exc
            mark("fetching", stage_start)
            result.fetched = fetched
            read_ok = sum(1 for f in fetched if f.status == "fetched")
            notify("fetching", "done", f"{read_ok}/{len(fetched)} pages read in full")

            # --- processing -------------------------------------------------
            check_deadline("analysis")
            notify("analysing", "running", "Scoring and trimming sources")
            stage_start = time.perf_counter()
            processed = process_sources(
                cleaned, fetched, logger, max_content_tokens=config.effective_content_budget
            )
            mark("analysing", stage_start)
            result.sources = processed
            if not processed:
                raise AgentError(
                    "every retrieved source was rejected as irrelevant or empty",
                    user_message=(
                        "Sources were found, but none of them actually addressed the "
                        "question. Try rephrasing it with more specific wording."
                    ),
                )
            notify("analysing", "done", f"{len(processed)} sources kept")

            # --- synthesis --------------------------------------------------
            check_deadline("summary generation")
            notify("summarising", "running", "Writing the cited summary")
            stage_start = time.perf_counter()
            try:
                summary = await asyncio.wait_for(
                    summarise(cleaned, processed, self._llm_client(logger), logger,
                              max_output_tokens=config.max_output_tokens),
                    timeout=max(10.0, deadline - time.perf_counter()),
                )
            except asyncio.TimeoutError as exc:
                raise DeadlineExceeded(
                    "summary generation exceeded the pipeline deadline "
                    f"({config.pipeline_deadline_seconds}s)",
                    user_message=(
                        f"The model did not respond within "
                        f"{config.pipeline_deadline_seconds:.0f}s, so the run was "
                        f"stopped. The sources were retrieved successfully — try "
                        f"again, or switch LLM_PROVIDER in .env."
                    ),
                ) from exc
            mark("summarising", stage_start)
            result.summary = summary
            result.answer = summary.full_text
            result.context_scale = summary.context_scale
            result.answer_truncated = summary.truncated
            result.missing_sections = summary.missing_sections
            result.content_tokens_sent = summary.content_tokens_sent
            notify("summarising", "done", f"{len(summary.answer)} characters")

            # --- verification ----------------------------------------------
            notify("verifying", "running", "Checking citations against retrieval")
            stage_start = time.perf_counter()
            result.citation_warnings = summary.citation_check.invalid_indices
            mark("verifying", stage_start)
            notify(
                "verifying",
                "warning" if result.citation_warnings else "done",
                f"{len(summary.citation_check.valid_indices)} citations verified"
                + (f", {len(result.citation_warnings)} invalid" if result.citation_warnings else ""),
            )

            usage = summary.llm_response
            result.provider_used = usage.provider
            result.model_used = usage.model
            result.fallback_from = list((usage.raw_meta or {}).get("fallback_from") or [])
            result.prompt_tokens = usage.prompt_tokens
            result.completion_tokens = usage.completion_tokens
            result.total_tokens = usage.total_tokens
            result.estimated_cost_usd = usage.estimated_cost_usd
            result.cost_note = usage.usage_note
            result.status = "completed"

        except Exception as exc:  # logged, then returned as a failed RunResult
            result.status = "failed"
            result.error_type = type(exc).__name__
            result.error = getattr(exc, "user_message", None) or str(exc)
            notify("failed", "failed", result.error)
            logger.log(
                E.RUN_FAILED,
                status=E.STATUS_FAILED,
                purpose="The run ended with an error",
                total_duration_ms=round((time.perf_counter() - started) * 1000, 2),
                error_type=result.error_type,
                error=str(exc),
                user_message=result.error,
                stage_ms={k: round(v, 2) for k, v in stage_ms.items()},
            )
        else:
            logger.log(
                E.RUN_COMPLETED,
                purpose="The run finished successfully",
                total_duration_ms=round((time.perf_counter() - started) * 1000, 2),
                sources_used=len(result.sources),
                citation_warnings=result.citation_warnings,
                context_scale=result.context_scale,
                content_tokens_sent=result.content_tokens_sent,
                answer_truncated=result.answer_truncated,
                missing_sections=result.missing_sections,
                provider_used=result.provider_used,
                model_used=result.model_used,
                fallback_from=result.fallback_from,
                answer_chars=len(result.answer),
                final_answer=result.answer,
                stage_ms={k: round(v, 2) for k, v in stage_ms.items()},
            )
        finally:
            result.duration_ms = (time.perf_counter() - started) * 1000
            result.stage_ms = stage_ms
            logger.close()
            try:
                result.report_path = write_report(logger.path)
            except OSError:
                result.report_path = None

        return result

    def run_sync(self, question: str, *, progress: ProgressCallback | None = None) -> RunResult:
        """Blocking wrapper, for Streamlit and the CLI."""
        return asyncio.run(self.run(question, progress=progress))


def run_question(config: Config, question: str, **kwargs: Any) -> RunResult:
    """Convenience entry point used by the CLI batch runner."""
    return ResearchAgent(config).run_sync(question, **kwargs)
