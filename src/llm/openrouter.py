"""OpenRouter adapter (OpenAI-compatible Chat Completions API).

OpenRouter exposes an OpenAI-shaped endpoint at ``/api/v1``, so this adapter
uses the official ``openai`` SDK pointed at that base URL rather than hand
-rolling HTTP. The SDK's own retry layer is disabled (``max_retries=0``) so
that backoff, jitter and the ``LLM_RETRY``/``RATE_LIMIT_HIT`` log events stay in
one place — ``utils.retry_async`` — exactly as the Groq adapter does.

Error classification is the load-bearing part: a 401/403 is permanent and must
reach the user, while 429/5xx are temporary and may be worth falling back over.
"""

from __future__ import annotations

import time
from typing import Any

from ..errors import ContextTooLargeError, LLMAuthError, LLMError, RateLimitError
from .base import LLMClient, LLMResponse

#: Sent by OpenRouter convention so a request can be attributed. These are
#: deliberately generic: no user, machine or project identity is transmitted.
DEFAULT_HEADERS = {
    "HTTP-Referer": "https://github.com/local/web-research-agent",
    "X-Title": "Web Research Agent",
}

DEFAULT_BASE_URL = "https://openrouter.ai/api/v1"


class OpenRouterClient(LLMClient):
    """Adapter for OpenRouter's OpenAI-compatible endpoint."""

    provider = "openrouter"

    def __init__(self, api_key: str, model: str, base_url: str = DEFAULT_BASE_URL) -> None:
        super().__init__(model)
        from openai import AsyncOpenAI  # imported lazily so tests run without the SDK

        self.base_url = base_url or DEFAULT_BASE_URL
        self._client = AsyncOpenAI(
            api_key=api_key,
            base_url=self.base_url,
            max_retries=0,
            default_headers=DEFAULT_HEADERS,
        )

    # ------------------------------------------------------------- generation
    async def complete(
        self,
        *,
        system: str,
        user: str,
        temperature: float = 0.2,
        max_output_tokens: int = 4096,
        json_mode: bool = False,
    ) -> LLMResponse:
        kwargs: dict[str, Any] = {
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
            raise _classify(exc, self.model) from exc
        latency_ms = (time.perf_counter() - started) * 1000

        # OpenRouter returns upstream provider errors inside a 200 body.
        error = getattr(response, "error", None)
        if error:
            raise _classify_payload_error(error, self.model)

        choices = getattr(response, "choices", None)
        if not choices:
            raise LLMError(
                f"OpenRouter ({self.model}) returned no choices. "
                f"Response id: {getattr(response, 'id', 'unknown')}"
            )

        message = choices[0].message
        text = (getattr(message, "content", None) or "").strip()
        if not text:
            finish = getattr(choices[0], "finish_reason", "unknown")
            raise LLMError(
                f"OpenRouter ({self.model}) returned an empty response "
                f"(finish_reason={finish}, max_tokens={max_output_tokens}). "
                f"If finish_reason is 'length', the output budget was consumed "
                f"before any content was produced."
            )

        usage = getattr(response, "usage", None)
        prompt_tokens = getattr(usage, "prompt_tokens", None) if usage else None
        completion_tokens = getattr(usage, "completion_tokens", None) if usage else None
        total_tokens = getattr(usage, "total_tokens", None) if usage else None
        if total_tokens is None and prompt_tokens is not None and completion_tokens is not None:
            total_tokens = prompt_tokens + completion_tokens

        cost, note = self.estimate_cost(prompt_tokens, completion_tokens)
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
            finish_reason=str(getattr(choices[0], "finish_reason", "") or ""),
            # The model that actually served the request; OpenRouter may route
            # a ":free" alias to one of several upstream providers.
            raw_meta={"served_by": getattr(response, "model", self.model) or self.model},
        )


def _status_of(exc: Exception) -> int | None:
    status = getattr(exc, "status_code", None)
    if isinstance(status, int):
        return status
    response = getattr(exc, "response", None)
    status = getattr(response, "status_code", None)
    return status if isinstance(status, int) else None


def _classify(exc: Exception, model: str) -> Exception:
    """Map an SDK exception onto this project's typed errors.

    The distinction that matters: 401/403 is permanent (surface it), 402 means
    the account is out of credit (permanent for this key), 429 and 5xx are
    temporary (retry, and fall back if another provider exists).
    """
    message = str(exc)
    status = _status_of(exc)
    lowered = message.lower()

    if status in (401, 403) or "invalid api key" in lowered or "no auth credentials" in lowered:
        return LLMAuthError(f"OpenRouter rejected the API key for {model}: {message}")
    if status == 402 or "insufficient credits" in lowered or "requires more credits" in lowered:
        return LLMAuthError(
            f"OpenRouter reports insufficient credits for {model}: {message}",
            user_message=(
                "Your OpenRouter account is out of credit for this model. Pick a "
                "':free' model in OPENROUTER_MODEL, or top up at "
                "https://openrouter.ai/credits."
            ),
        )
    if status == 413 or "context length" in lowered or "too large" in lowered:
        return ContextTooLargeError(f"OpenRouter rejected the request as too large: {message}")
    if status == 429 or "rate limit" in lowered or "quota" in lowered:
        return RateLimitError(f"OpenRouter rate limit on {model}: {message}")
    if status is not None and status >= 500:
        return LLMError(f"OpenRouter upstream error {status} on {model}: {message}")
    return LLMError(f"OpenRouter call failed on {model}: {message}")


def _classify_payload_error(error: Any, model: str) -> Exception:
    """OpenRouter can report an upstream failure inside a 200 response body."""
    if isinstance(error, dict):
        code = error.get("code")
        message = str(error.get("message", error))
    else:
        code = getattr(error, "code", None)
        message = str(getattr(error, "message", error))
    status = code if isinstance(code, int) else None

    class _Wrapped(Exception):
        status_code = status

    wrapped = _Wrapped(message)
    return _classify(wrapped, model)
