"""Groq adapter (``groq`` SDK, OpenAI-style chat completions).

Groq ships an async client, so this adapter awaits it directly instead of
going through a thread. The SDK's own retry layer is disabled
(``max_retries=0``) so that retries, backoff and the ``LLM_RETRY`` log event
live in one place: ``summarizer``/``planner`` via ``utils.retry_async``.
"""

from __future__ import annotations

import time

from ..errors import ContextTooLargeError, LLMError, RateLimitError
from .base import LLMClient, LLMResponse


class GroqClient(LLMClient):
    """Adapter for Groq's hosted open models."""

    provider = "groq"

    def __init__(self, api_key: str, model: str) -> None:
        super().__init__(model)
        from groq import AsyncGroq  # imported lazily so tests run without the SDK

        self._client = AsyncGroq(api_key=api_key, max_retries=0)

    async def complete(
        self,
        *,
        system: str,
        user: str,
        temperature: float = 0.2,
        max_output_tokens: int = 4096,
        json_mode: bool = False,
    ) -> LLMResponse:
        kwargs: dict[str, object] = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "temperature": temperature,
            "max_tokens": max_output_tokens,
        }
        if json_mode:
            kwargs["response_format"] = {"type": "json_object"}

        started = time.perf_counter()
        try:
            response = await self._client.chat.completions.create(**kwargs)
        except Exception as exc:
            message = str(exc)
            status = getattr(exc, "status_code", None)
            # A 413 is reported by Groq with code "rate_limit_exceeded", but it
            # is NOT transient: the request is simply bigger than the per-minute
            # token allowance and will fail identically on every retry. It must
            # be separated from a true 429, or the agent burns its backoff
            # budget re-sending a request that cannot ever succeed.
            if status == 413 or "413" in message or "Request too large" in message:
                raise ContextTooLargeError(
                    f"Groq rejected the request as too large: {message}"
                ) from exc
            if status == 429 or "429" in message or "rate_limit" in message.lower():
                raise RateLimitError(f"Groq rate limit: {message}") from exc
            raise LLMError(f"Groq call failed: {message}") from exc
        latency_ms = (time.perf_counter() - started) * 1000

        text = (response.choices[0].message.content or "").strip()
        usage = getattr(response, "usage", None)
        prompt_tokens = getattr(usage, "prompt_tokens", None) if usage else None
        completion_tokens = getattr(usage, "completion_tokens", None) if usage else None
        total_tokens = getattr(usage, "total_tokens", None) if usage else None
        cost, note = self.estimate_cost(prompt_tokens, completion_tokens)
        if not text:
            # Reasoning models (gpt-oss) spend the output budget on hidden
            # reasoning tokens first. With too small a cap the content comes
            # back empty and the finish reason is "length", so say that
            # explicitly instead of raising a blank error.
            finish = getattr(response.choices[0], "finish_reason", "unknown")
            raise LLMError(
                f"Groq ({self.model}) returned an empty response "
                f"(finish_reason={finish}, completion_tokens={completion_tokens}, "
                f"max_tokens={max_output_tokens}). If finish_reason is 'length', "
                f"the output budget was consumed before any content was produced."
            )
        return LLMResponse(
            text=text,
            provider=self.provider,
            model=self.model,
            latency_ms=latency_ms,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=total_tokens,
            estimated_cost_usd=cost,
            usage_note=note,
            finish_reason=str(
                getattr(response.choices[0], "finish_reason", "") or ""
            ),
        )
