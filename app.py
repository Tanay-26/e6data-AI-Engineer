"""Streamlit front end for the research agent.

Presentation only: this module never calls a search or model API directly, it
only drives ``ResearchAgent`` and renders what comes back.
"""

from __future__ import annotations

import json
from pathlib import Path

import streamlit as st

from src.agent import ResearchAgent, RunResult
from src.config import KEY_SOURCES, Config
from src.errors import ConfigError
from src.logging_system import events as E
from src.logging_system.reporter import read_jsonl, summarise

OUTCOME = (
    "Given a user's research question, the agent retrieves relevant information "
    "from multiple live web sources and produces a structured, evidence-grounded "
    "summary with clickable source references, while recording a complete, "
    "human-readable execution trace."
)

EXAMPLE_QUESTIONS = [
    "What are the main differences between Apache Kafka and RabbitMQ?",
    "How does retrieval-augmented generation reduce hallucination in LLMs?",
    "What is the current state of solid-state battery commercialisation?",
    "What are the biggest cybersecurity risks for small businesses in 2026?",
]

STAGE_LABELS = {
    "planning": "1. Planning",
    "searching": "2. Searching",
    "fetching": "3. Fetching pages",
    "analysing": "4. Analysing",
    "summarising": "5. Summarising",
    "verifying": "6. Verifying citations",
}

st.set_page_config(page_title="Research Agent", page_icon="🔎", layout="wide")


# --------------------------------------------------------------------- state
def _load_config() -> tuple[Config | None, str]:
    try:
        return Config.load(), ""
    except ConfigError as exc:
        return None, str(exc)


def _recent_runs(config: Config, limit: int = 10) -> list[dict]:
    runs_dir = config.runs_dir
    if not runs_dir.exists():
        return []
    files = sorted(runs_dir.glob("run_*.jsonl"), reverse=True)[:limit]
    out = []
    for path in files:
        try:
            out.append(summarise(read_jsonl(path)) | {"path": str(path)})
        except (OSError, ValueError):
            continue
    return out


# --------------------------------------------------------------------- views
def render_header() -> None:
    st.title("🔎 Web Research Agent")
    st.caption(OUTCOME)


def render_missing_keys(config: Config) -> None:
    missing = config.missing_keys()
    lines = []
    for name in missing:
        first = name.split(" or ")[0]
        lines.append(f"- **`{name}`** — get it at {KEY_SOURCES.get(first, 'see .env.example')}")
    st.warning(
        "**The agent cannot run yet: an API key is missing.**\n\n"
        + "\n".join(lines)
        + "\n\nCopy `.env.example` to `.env`, paste the key(s) in, and restart the app."
    )


def render_result(result: RunResult) -> None:
    if result.status != "completed":
        if result.error_type in ("LLMAuthError", "ProviderAuthError"):
            st.error(
                f"**An API key was rejected.** {result.error}\n\n"
                f"Fix the key in `.env`, then restart the app. The agent did not "
                f"fall back to another provider, because a rejected key is a "
                f"configuration problem rather than a temporary outage."
            )
        else:
            st.error(f"**The run did not finish.** {result.error}")
        st.caption(
            f"Execution ID `{result.execution_id}` — the full trace is in "
            f"`{result.log_path}`."
        )
        return

    if result.answer_truncated or result.missing_sections:
        st.warning(
            f"**The answer is incomplete.** The model stopped before finishing"
            + (f" and is missing: {', '.join(result.missing_sections)}."
               if result.missing_sections else ".")
            + " Raise `MAX_OUTPUT_TOKENS` in `.env`, or pick a less verbose model."
        )

    if result.fallback_from:
        st.info(
            f"**Provider fallback.** "
            f"`{'`, `'.join(result.fallback_from)}` was temporarily unavailable, so "
            f"**{result.provider_used}** (`{result.model_used}`) answered instead. "
            f"The run completed normally — see the execution log for what the first "
            f"provider reported."
        )

    if result.context_scale < 1.0:
        st.info(
            f"**Context auto-reduced.** The model provider rejected the first "
            f"request as too large, so the agent shortened the retrieved content "
            f"to {result.context_scale:.0%} "
            f"({result.content_tokens_sent:,} content tokens) and retried — "
            f"instead of failing the run. All {len(result.sources)} sources are "
            f"still cited below."
        )

    if result.citation_warnings:
        st.warning(
            f"Citation check: the answer referenced source number(s) "
            f"{result.citation_warnings}, which were not retrieved in this run. "
            f"Treat those claims with caution."
        )

    st.markdown(result.answer)

    with st.expander(f"Sources ({len(result.sources)})", expanded=False):
        for item in result.sources:
            fetched = item.source.status == "fetched"
            st.markdown(
                f"**[{item.index}] [{item.title}]({item.url})**  \n"
                f"Fetch status: {'✅ full page read' if fetched else '⚠️ snippet only'}"
                f"{'' if fetched else f' — {item.source.error}'}  \n"
                f"Relevance: `{item.relevance:.2f}` · Characters used: `{item.used_chars}`"
            )
            st.caption(item.content[:300].replace("\n", " ") + "…")
            st.divider()

    with st.expander("Execution details", expanded=False):
        left, right = st.columns(2)
        with left:
            st.markdown(f"**Execution ID:** `{result.execution_id}`")
            st.markdown(f"**Total duration:** {result.duration_ms / 1000:.2f}s")
            st.markdown(f"**Sources used:** {len(result.sources)}")
            if result.provider_used:
                st.markdown(
                    f"**Answered by:** {result.provider_used} "
                    f"(`{result.model_used}`)"
                    + (f" — after {', '.join(result.fallback_from)} was unavailable"
                       if result.fallback_from else "")
                )
            st.markdown(
                f"**Context sent:** {result.content_tokens_sent:,} tokens"
                + ("" if result.context_scale >= 1.0
                   else f" (auto-reduced to {result.context_scale:.0%})")
            )
            if result.total_tokens is not None:
                st.markdown(
                    f"**Tokens (summary call):** {result.total_tokens} "
                    f"({result.prompt_tokens} in / {result.completion_tokens} out)"
                )
            else:
                st.markdown("**Tokens:** unavailable — the provider did not report usage")
            if result.estimated_cost_usd is not None:
                st.markdown(f"**Estimated cost:** ${result.estimated_cost_usd:.6f}")
            else:
                st.markdown(f"**Estimated cost:** unavailable — {result.cost_note}")
        with right:
            st.markdown("**Time per stage**")
            for stage, label in STAGE_LABELS.items():
                if stage in result.stage_ms:
                    st.markdown(f"- {label}: `{result.stage_ms[stage] / 1000:.2f}s`")
        st.markdown(f"**Log file:** `{result.log_path}`")
        st.markdown(f"**Readable report:** `{result.report_path}`")
        if result.plan:
            st.markdown("**Research plan**")
            st.json(result.plan.as_dict())


# ---------------------------------------------------------------------- main
config, config_error = _load_config()
render_header()

if config is None:
    st.error(f"Configuration problem: {config_error}")
    st.stop()

with st.sidebar:
    st.header("Settings")
    st.caption(f"LLM provider: **{config.active_provider or 'none configured'}**")
    st.caption(f"Model: `{config.active_model or 'none'}`")
    if config.fallback_providers:
        st.caption(f"Fallback: {' → '.join(config.fallback_providers)}")
    elif config.active_provider:
        st.caption("Fallback: none configured")
    max_sources = st.slider("Max sources", 3, 15, config.max_sources_total)
    timeout = st.slider("Per-page timeout (s)", 5, 30, int(config.fetch_timeout_seconds))
    st.divider()
    st.header("Recent runs")
    for run in _recent_runs(config):
        icon = {"completed": "✅", "failed": "❌"}.get(run["status"], "•")
        duration = run["total_duration_ms"]
        st.caption(
            f"{icon} `{run['execution_id'][4:]}` · "
            f"{(run['question'] or '(no question)')[:40]} · "
            f"{(duration / 1000):.1f}s · {run['pages_retrieved']} pages"
            if duration is not None
            else f"{icon} `{run['execution_id'][4:]}` · {(run['question'] or '')[:40]}"
        )

runnable = config.is_runnable
if not runnable:
    render_missing_keys(config)

if "question" not in st.session_state:
    st.session_state.question = ""

st.subheader("Ask a research question")
cols = st.columns(len(EXAMPLE_QUESTIONS))
for col, example in zip(cols, EXAMPLE_QUESTIONS):
    if col.button(example[:34] + "…", help=example, use_container_width=True):
        st.session_state.question = example

question = st.text_area(
    "Your question",
    key="question",
    height=90,
    placeholder="e.g. What are the trade-offs between columnar and row-based storage engines?",
)

go = st.button(
    "🔎 Research",
    type="primary",
    disabled=not runnable or st.session_state.get("running", False),
)

if go:
    st.session_state.running = True
    config = Config.load()
    config = type(config)(
        **{**config.__dict__, "max_sources_total": max_sources, "fetch_timeout_seconds": float(timeout)}
    )
    agent = ResearchAgent(config)

    status_box = st.status("Researching…", expanded=True)
    stage_lines: dict[str, str] = {}

    def progress(stage: str, status: str, detail: str) -> None:
        icon = {"running": "⏳", "done": "✅", "warning": "⚠️", "failed": "❌"}.get(status, "•")
        stage_lines[stage] = f"{icon} {STAGE_LABELS.get(stage, stage)} — {detail}"
        status_box.write("\n\n".join(stage_lines.values()))

    try:
        result = agent.run_sync(question, progress=progress)
    finally:
        st.session_state.running = False

    status_box.update(
        label=(
            f"Done in {result.duration_ms / 1000:.1f}s"
            if result.status == "completed"
            else "Run failed"
        ),
        state="complete" if result.status == "completed" else "error",
        expanded=False,
    )
    render_result(result)
