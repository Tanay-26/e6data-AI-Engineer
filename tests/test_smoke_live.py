"""LIVE tests — these hit the real Tavily and LLM APIs and cost real credits.

They are skipped automatically unless the corresponding keys are present, so
the default `pytest -q` run is fully offline. Run them explicitly with:

    pytest -m live
"""

from __future__ import annotations

import os

import pytest

from src.agent import ResearchAgent
from src.config import Config
from src.logging_system import events as E
from src.logging_system.reporter import read_jsonl, summarise

pytestmark = pytest.mark.live


def _live_config() -> Config:
    """Load the real environment, bypassing the key-clearing fixture."""
    from dotenv import dotenv_values

    values = {k: v for k, v in dotenv_values(".env").items() if v}
    for key, value in values.items():
        os.environ.setdefault(key, value)
    return Config.load(env_file=".env")


@pytest.fixture
def live_config(monkeypatch) -> Config:
    monkeypatch.undo()                 # restore the real keys cleared by conftest
    config = _live_config()
    if not config.is_runnable:
        pytest.skip(f"live test skipped: missing {config.missing_keys()}")
    return config


async def test_live_search_returns_real_urls(live_config):
    """LIVE: one real Tavily query must return real, absolute URLs."""
    from src.search import TavilyBackend

    results = await TavilyBackend(live_config.tavily_api_key).search(
        "columnar storage engine advantages", 3
    )
    assert results
    assert all(r.url.startswith("http") for r in results)
    assert all(r.title for r in results)


async def test_live_llm_responds(live_config):
    """LIVE: the configured provider must answer and report its model."""
    from src.llm import build_llm_client

    client = build_llm_client(live_config)
    response = await client.complete(
        system="Answer in exactly one word.", user="What colour is a clear midday sky?",
        # Large enough for a reasoning model: gpt-oss spends output budget on
        # hidden reasoning before emitting content.
        max_output_tokens=512,
    )
    assert response.text
    assert response.model
    assert response.latency_ms > 0


async def test_live_end_to_end_run_produces_a_cited_answer_and_a_log(live_config):
    """LIVE: a full run must cite only sources it actually retrieved."""
    agent = ResearchAgent(live_config)
    result = await agent.run("What is columnar storage and why is it used for analytics?")

    assert result.status == "completed", result.error
    assert result.sources
    assert "## Sources" in result.answer
    assert result.citation_warnings == []
    for item in result.sources:
        assert item.url in result.answer

    stats = summarise(read_jsonl(result.log_path))
    assert stats["status"] == "completed"
    assert stats["pages_retrieved"] + stats["pages_failed"] > 0
    assert E.RUN_COMPLETED in [e["event"] for e in read_jsonl(result.log_path)]
