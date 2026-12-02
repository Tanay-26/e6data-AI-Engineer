"""Provider fallback: try the next configured provider when one is unavailable.

The rule this module exists to enforce is narrow on purpose. Falling back is
right when a provider is *temporarily* unable to serve us — a rate limit, an
exhausted daily quota, a 5xx. Falling back is wrong when the request itself or
the configuration is at fault: a bad API key, a malformed request or a bug
would simply fail again on the next provider, and hiding it behind a second
provider turns a loud, fixable error into a silent mystery.

Each provider is tried **at most once per call**, in order, so there is no way
to loop. Inner per-provider retries (backoff, jitter) still happen one level up
in ``utils.retry_async``.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from ..errors import (
    AllProvidersFailed,
    ContextTooLargeError,
    LLMAuthError,
    LLMError,
    RateLimitError,
)
from .base import LLMClient, LLMResponse

#: Called with a dict describing each fallback, so the agent can log it.
FallbackCallback = Callable[[dict[str, Any]], None]


def is_temporary(exc: BaseException) -> bool:
    """True when another provider is worth trying.

    Temporary: rate limits and quota exhaustion (``RateLimitError``), and
    upstream server failures (a plain ``LLMError`` carrying a 5xx or an
    overload message).

    Never temporary: ``LLMAuthError`` (bad key — fix the key),
    ``ContextTooLargeError`` (the request is too big; handled by shrinking, and
    another provider would likely reject it too), and anything that is not an
    ``LLMError`` at all, which means a bug in this codebase.
    """
    if isinstance(exc, (LLMAuthError, ContextTooLargeError)):
        return False
    if isinstance(exc, RateLimitError):
        return True
    if not isinstance(exc, LLMError):
        return False
    text = str(exc).lower()
    markers = ("500", "502", "503", "504", "high demand", "overload",
               "unavailable", "timeout", "timed out", "connection error")
    return any(marker in text for marker in markers)


class FallbackLLMClient(LLMClient):
    """Tries each client in order, moving on only for temporary failures."""

    provider = "fallback"

    def __init__(
        self,
        clients: list[LLMClient],
        *,
        on_fallback: FallbackCallback | None = None,
    ) -> None:
        if not clients:
            raise ValueError("FallbackLLMClient needs at least one client")
        super().__init__(clients[0].model)
        self.clients = clients
        self.on_fallback = on_fallback
        #: The client that served the most recent successful call.
        self.active: LLMClient = clients[0]

    @property
    def provider_names(self) -> list[str]:
        return [client.provider for client in self.clients]

    async def complete(
        self,
        *,
        system: str,
        user: str,
        temperature: float = 0.2,
        max_output_tokens: int = 4096,
        json_mode: bool = False,
    ) -> LLMResponse:
        failures: list[tuple[str, BaseException]] = []

        for index, client in enumerate(self.clients):
            try:
                response = await client.complete(
                    system=system,
                    user=user,
                    temperature=temperature,
                    max_output_tokens=max_output_tokens,
                    json_mode=json_mode,
                )
            except Exception as exc:
                failures.append((client.provider, exc))
                is_last = index == len(self.clients) - 1
                if is_last or not is_temporary(exc):
                    if index == 0 or not is_temporary(exc):
                        raise
                    raise AllProvidersFailed(
                        "every configured provider failed: "
                        + "; ".join(f"{name}: {err}" for name, err in failures)
                    ) from exc
                nxt = self.clients[index + 1]
                if self.on_fallback is not None:
                    self.on_fallback(
                        {
                            "from_provider": client.provider,
                            "from_model": client.model,
                            "to_provider": nxt.provider,
                            "to_model": nxt.model,
                            "reason": type(exc).__name__,
                            "error": str(exc),
                            "attempt": index + 1,
                        }
                    )
                continue

            self.active = client
            self.model = client.model
            if index > 0:
                response.raw_meta = dict(response.raw_meta or {})
                response.raw_meta["fallback_from"] = [name for name, _ in failures]
                response.raw_meta["fallback_used"] = True
            return response

        # Unreachable: the loop either returns or raises.
        raise AllProvidersFailed("no provider produced a response")
