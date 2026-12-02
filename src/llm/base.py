"""Provider-agnostic LLM interface.

One narrow interface (``LLMClient.complete``) with two adapters. The pipeline
never imports a provider SDK directly, so swapping providers is a config change
and tests can inject a fake client without patching an SDK.
"""

from __future__ import annotations

import abc
from dataclasses import dataclass, field
from typing import Any

#: Published prices in USD per 1M tokens, with the date they were read.
#: If a model is absent, cost is reported as ``unavailable`` rather than guessed.
PRICE_TABLE: dict[str, dict[str, Any]] = {}


@dataclass(slots=True)
class LLMResponse:
    """What every adapter returns, regardless of provider."""

    text: str
    provider: str
    model: str
    latency_ms: float
    retries: int = 0
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    total_tokens: int | None = None
    #: ``None`` when no verified price exists for this model.
    estimated_cost_usd: float | None = None
    #: Why usage or cost is missing, when it is.
    usage_note: str = ""
    #: Provider's finish reason. "length" means the output hit the token cap
    #: and the text is cut off mid-answer.
    finish_reason: str = ""

    @property
    def was_truncated(self) -> bool:
        """True when the provider stopped because the output budget ran out."""
        return str(self.finish_reason).lower() in ("length", "max_tokens")
    raw_meta: dict[str, Any] = field(default_factory=dict)

    def usage_dict(self) -> dict[str, Any]:
        """Usage fields in the shape the logger writes."""
        if self.prompt_tokens is None and self.completion_tokens is None:
            return {"usage": "unavailable", "usage_note": self.usage_note or
                    "the provider did not return token counts"}
        return {
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
            "total_tokens": self.total_tokens,
            "estimated_cost_usd": self.estimated_cost_usd,
            "cost_note": self.usage_note or "",
        }


class LLMClient(abc.ABC):
    """Minimal interface the agent depends on."""

    provider: str = "unknown"

    def __init__(self, model: str) -> None:
        self.model = model

    @abc.abstractmethod
    async def complete(
        self,
        *,
        system: str,
        user: str,
        temperature: float = 0.2,
        max_output_tokens: int = 4096,
        json_mode: bool = False,
    ) -> LLMResponse:
        """Generate a completion. Raises ``LLMError``/``RateLimitError`` on failure."""

    def estimate_cost(
        self, prompt_tokens: int | None, completion_tokens: int | None
    ) -> tuple[float | None, str]:
        """Cost in USD from ``PRICE_TABLE``, or ``(None, reason)``."""
        entry = PRICE_TABLE.get(f"{self.provider}:{self.model}")
        if entry is None:
            return None, (
                f"no verified published price recorded for {self.provider}:{self.model}"
            )
        if prompt_tokens is None or completion_tokens is None:
            return None, "the provider did not return token counts"
        cost = (
            prompt_tokens * entry["input_per_1m"] + completion_tokens * entry["output_per_1m"]
        ) / 1_000_000
        return round(cost, 8), f"priced from {entry['source']} as read on {entry['read_on']}"
