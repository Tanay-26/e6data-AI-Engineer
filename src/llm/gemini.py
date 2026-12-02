"""Google Gemini adapter (``google-genai`` SDK).

The SDK call is synchronous, so it runs in a worker thread via
``asyncio.to_thread``; that keeps the pipeline's event loop free for the
concurrent page fetches happening around it.

Model IDs drift. Rather than trusting a hardcoded name, the adapter can
resolve the configured model against the live ``models.list()`` and fall back
to the newest available Flash-class model, logging which one it picked.
"""

from __future__ import annotations

import asyncio
import time
from typing import Any

from ..errors import LLMError, RateLimitError
from .base import LLMClient, LLMResponse

#: Preference order used only when the configured model is unavailable.
_FALLBACK_SUBSTRINGS = ("flash-lite", "flash", "pro")


class GeminiClient(LLMClient):
    """Adapter for the Gemini developer API."""

    provider = "gemini"

    def __init__(self, api_key: str, model: str) -> None:
        super().__init__(model)
        from google import genai  # imported lazily so tests run without the SDK

        self._genai = genai
        self._client = genai.Client(api_key=api_key)
        self._resolved = False
        self.model_resolution_note = ""

    # ------------------------------------------------------------- resolving
    def available_models(self) -> list[str]:
        """Model IDs the key can use for text generation, newest-looking first."""
        names: list[str] = []
        for model in self._client.models.list():
            actions = getattr(model, "supported_actions", None) or []
            if actions and "generateContent" not in actions:
                continue
            name = (getattr(model, "name", "") or "").removeprefix("models/")
            if name:
                names.append(name)
        return names

    def resolve_model(self) -> str:
        """Ensure ``self.model`` exists for this key; otherwise pick a fallback."""
        if self._resolved:
            return self.model
        try:
            available = self.available_models()
        except Exception as exc:  # network/permission problem: keep configured name
            self.model_resolution_note = f"could not list models ({exc}); using configured ID"
            self._resolved = True
            return self.model
        if self.model in available:
            self.model_resolution_note = "configured model is available"
        else:
            picked = ""
            for substring in _FALLBACK_SUBSTRINGS:
                matches = [m for m in available if substring in m and "preview" not in m]
                if matches:
                    picked = sorted(matches, reverse=True)[0]
                    break
            if not picked and available:
                picked = available[0]
            if not picked:
                raise LLMError("No Gemini models are available for this API key.")
            self.model_resolution_note = (
                f"configured model {self.model!r} is not available for this key; "
                f"using {picked!r} instead"
            )
            self.model = picked
        self._resolved = True
        return self.model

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
        from google.genai import types

        await asyncio.to_thread(self.resolve_model)

        config = types.GenerateContentConfig(
            system_instruction=system,
            temperature=temperature,
            max_output_tokens=max_output_tokens,
            response_mime_type="application/json" if json_mode else "text/plain",
        )
        started = time.perf_counter()
        try:
            response = await asyncio.to_thread(
                self._client.models.generate_content,
                model=self.model,
                contents=user,
                config=config,
            )
        except Exception as exc:
            latency_ms = (time.perf_counter() - started) * 1000
            message = str(exc)
            if "429" in message or "RESOURCE_EXHAUSTED" in message or "rate" in message.lower():
                raise RateLimitError(f"Gemini rate limit after {latency_ms:.0f}ms: {message}") from exc
            raise LLMError(f"Gemini call failed: {message}") from exc
        latency_ms = (time.perf_counter() - started) * 1000

        text = (getattr(response, "text", None) or "").strip()
        usage = getattr(response, "usage_metadata", None)
        prompt_tokens = getattr(usage, "prompt_token_count", None) if usage else None
        completion_tokens = getattr(usage, "candidates_token_count", None) if usage else None
        total_tokens = getattr(usage, "total_token_count", None) if usage else None
        if total_tokens is None and prompt_tokens is not None and completion_tokens is not None:
            total_tokens = prompt_tokens + completion_tokens

        cost, note = self.estimate_cost(prompt_tokens, completion_tokens)
        if not text:
            raise LLMError(
                f"Gemini returned an empty response "
                f"(finish reason: {_finish_reason(response)})"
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
            raw_meta={"model_resolution": self.model_resolution_note},
        )


def _finish_reason(response: Any) -> str:
    candidates = getattr(response, "candidates", None) or []
    if candidates:
        return str(getattr(candidates[0], "finish_reason", "unknown"))
    return "unknown"
