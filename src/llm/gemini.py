"""Google Gemini adapter (``google-genai`` SDK).

The SDK call is synchronous, so it runs in a worker thread via
``asyncio.to_thread``; that keeps the pipeline's event loop free for the
concurrent page fetches happening around it.

**Model IDs drift, and the model list cannot be trusted.** Verified on
2026-12-02: ``models.list()`` returns ``gemini-2.5-flash``, but generating with
it fails with ``404 ... is no longer available``. Newer models can also return
``503 ... experiencing high demand``. So the adapter keeps an ordered list of
candidates — the configured model first, then the newest non-preview Flash
models the key can see — and walks down it when a model is retired or
overloaded. Which model actually served the request is recorded in the log.
"""

from __future__ import annotations

import asyncio
import re
import time
from typing import Any

from ..errors import LLMError, RateLimitError
from .base import LLMClient, LLMResponse

#: Model name fragments that are not general-purpose text models.
_EXCLUDED_FRAGMENTS = ("image", "embedding", "tts", "audio", "omni", "preview", "vision")
#: Status codes that mean "try the next model" rather than "give up".
_MODEL_UNUSABLE = ("404", "NOT_FOUND", "503", "UNAVAILABLE", "high demand")

_VERSION = re.compile(r"gemini-(\d+)(?:\.(\d+))?")


def _version_key(name: str) -> tuple[int, int, int]:
    """Sort key placing newer Gemini versions first, Flash before Flash-Lite."""
    match = _VERSION.search(name)
    major = int(match.group(1)) if match else 0
    minor = int(match.group(2) or 0) if match else 0
    # Prefer plain Flash over Flash-Lite at the same version.
    tier = 0 if name.endswith("-lite") else 1
    return (major, minor, tier)


class GeminiClient(LLMClient):
    """Adapter for the Gemini developer API."""

    provider = "gemini"

    def __init__(self, api_key: str, model: str) -> None:
        super().__init__(model)
        from google import genai  # imported lazily so tests run without the SDK

        self._genai = genai
        self._client = genai.Client(api_key=api_key)
        self._candidates: list[str] | None = None
        #: Models proven unusable during this process, so they are skipped later.
        self._dead: set[str] = set()
        self.model_resolution_note = ""

    # ------------------------------------------------------------- resolving
    def available_models(self) -> list[str]:
        """Text-generation model IDs this key can see."""
        names: list[str] = []
        for model in self._client.models.list():
            actions = getattr(model, "supported_actions", None) or []
            if actions and "generateContent" not in actions:
                continue
            name = (getattr(model, "name", "") or "").removeprefix("models/")
            if name:
                names.append(name)
        return names

    def candidate_models(self) -> list[str]:
        """The configured model, then newest-first fallbacks from the live list."""
        if self._candidates is not None:
            return [m for m in self._candidates if m not in self._dead]
        candidates = [self.model] if self.model else []
        try:
            available = self.available_models()
        except Exception as exc:
            self.model_resolution_note = f"could not list models ({exc}); using configured ID only"
            self._candidates = candidates
            return list(candidates)
        usable = [
            name for name in available
            if "flash" in name and not any(bad in name for bad in _EXCLUDED_FRAGMENTS)
        ]
        for name in sorted(usable, key=_version_key, reverse=True):
            if name not in candidates:
                candidates.append(name)
        if not candidates:
            raise LLMError("No Gemini text models are available for this API key.")
        self._candidates = candidates
        return [m for m in candidates if m not in self._dead]

    # ------------------------------------------------------------- generation
    def _generate(self, model: str, system: str, user: str, temperature: float,
                  max_output_tokens: int, json_mode: bool) -> Any:
        from google.genai import types

        config = types.GenerateContentConfig(
            system_instruction=system,
            temperature=temperature,
            max_output_tokens=max_output_tokens,
            response_mime_type="application/json" if json_mode else "text/plain",
        )
        return self._client.models.generate_content(model=model, contents=user, config=config)

    async def complete(
        self,
        *,
        system: str,
        user: str,
        temperature: float = 0.2,
        max_output_tokens: int = 4096,
        json_mode: bool = False,
    ) -> LLMResponse:
        candidates = await asyncio.to_thread(self.candidate_models)
        started = time.perf_counter()
        last_error: Exception | None = None
        tried: list[str] = []

        for model in candidates:
            tried.append(model)
            try:
                response = await asyncio.to_thread(
                    self._generate, model, system, user, temperature,
                    max_output_tokens, json_mode,
                )
            except Exception as exc:
                message = str(exc)
                if "429" in message or "RESOURCE_EXHAUSTED" in message:
                    raise RateLimitError(f"Gemini rate limit on {model}: {message}") from exc
                if any(marker in message for marker in _MODEL_UNUSABLE):
                    # Retired or overloaded: remember it and try the next model.
                    self._dead.add(model)
                    last_error = exc
                    continue
                raise LLMError(f"Gemini call failed on {model}: {message}") from exc

            text = (getattr(response, "text", None) or "").strip()
            if not text:
                raise LLMError(
                    f"Gemini ({model}) returned an empty response "
                    f"(finish reason: {_finish_reason(response)})"
                )

            latency_ms = (time.perf_counter() - started) * 1000
            if model != self.model:
                self.model_resolution_note = (
                    f"configured model {self.model!r} was unusable; served by {model!r} "
                    f"after trying {tried[:-1]}"
                )
                self.model = model
            elif not self.model_resolution_note:
                self.model_resolution_note = "configured model served the request"

            usage = getattr(response, "usage_metadata", None)
            prompt_tokens = getattr(usage, "prompt_token_count", None) if usage else None
            completion_tokens = getattr(usage, "candidates_token_count", None) if usage else None
            total_tokens = getattr(usage, "total_token_count", None) if usage else None
            if total_tokens is None and prompt_tokens is not None and completion_tokens is not None:
                total_tokens = prompt_tokens + completion_tokens
            cost, note = self.estimate_cost(prompt_tokens, completion_tokens)

            return LLMResponse(
                text=text,
                provider=self.provider,
                model=model,
                latency_ms=latency_ms,
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                total_tokens=total_tokens,
                estimated_cost_usd=cost,
                usage_note=note,
                finish_reason=_finish_reason(response),
                raw_meta={"model_resolution": self.model_resolution_note, "models_tried": tried},
            )

        raise LLMError(
            f"Every Gemini model was unusable (tried {tried}). Last error: {last_error}"
        )


def _finish_reason(response: Any) -> str:
    candidates = getattr(response, "candidates", None) or []
    if candidates:
        return str(getattr(candidates[0], "finish_reason", "unknown"))
    return "unknown"
