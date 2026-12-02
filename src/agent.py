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
from .llm import build_llm_client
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

    # ------------------------------------------------------------- resources
    def _llm_client(self) -> LLMClient:
        if self._llm is None:
            self._llm = build_llm_client(self.config)
        return self._llm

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
            plan, plan_response, plan_failure = await create_plan(
                cleaned, self._llm_client(), max_queries=config.max_queries, logger=logger
            )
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
                cleaned, fetched, logger, max_content_tokens=config.max_content_tokens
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
            summary = await summarise(cleaned, processed, self._llm_client(), logger)
            mark("summarising", stage_start)
            result.summary = summary
            result.answer = summary.full_text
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
