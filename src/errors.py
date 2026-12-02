"""Typed exceptions for the research agent.

Every failure that can reach a user is one of these, so the UI can render a
friendly message instead of a stack trace and the logger can record a stable
``error_type`` field.
"""

from __future__ import annotations


class AgentError(Exception):
    """Base class for every error this agent raises deliberately."""

    #: Short, stable identifier written into logs.
    code: str = "agent_error"
    #: Message safe to display to an end user.
    user_message: str = "Something went wrong while researching."

    def __init__(self, message: str = "", *, user_message: str | None = None) -> None:
        super().__init__(message or self.user_message)
        if user_message is not None:
            self.user_message = user_message


class ConfigError(AgentError):
    """Configuration is missing or invalid (e.g. no API key)."""

    code = "config_error"
    user_message = "The agent is not configured correctly."


class InputValidationError(AgentError):
    """The user's question failed validation."""

    code = "input_validation_error"
    user_message = "That question could not be used."


class SearchError(AgentError):
    """The search provider failed or returned nothing usable."""

    code = "search_error"
    user_message = "Web search failed."


class ProviderAuthError(SearchError):
    """The search provider rejected our credentials (401/403).

    Separated from ``NoResultsError`` because the two need opposite responses:
    one means "rephrase the question", the other means "fix your API key".
    """

    code = "provider_auth_error"
    user_message = (
        "The search provider rejected the API key. Check TAVILY_API_KEY in .env "
        "— get a fresh key at https://app.tavily.com/home."
    )


class NoResultsError(SearchError):
    """Search succeeded but produced zero usable sources."""

    code = "no_results"
    user_message = "No web sources were found for that question."


class FetchError(AgentError):
    """A single page could not be retrieved or extracted."""

    code = "fetch_error"
    user_message = "A source page could not be retrieved."


class LLMError(AgentError):
    """The language model call failed after all retries."""

    code = "llm_error"
    user_message = "The language model did not respond."


class ContextTooLargeError(LLMError):
    """The prompt exceeds what the provider will accept in one request.

    Distinct from ``RateLimitError``: waiting does not help, so this is never
    retried. Lower ``MAX_CONTENT_TOKENS`` or use a provider with a larger
    per-request allowance.
    """

    code = "context_too_large"
    user_message = (
        "The retrieved content was too large for the model's per-request limit. "
        "Lower MAX_CONTENT_TOKENS in .env and try again."
    )


class LLMAuthError(LLMError):
    """The model provider rejected our credentials (401/403).

    Kept distinct from ``RateLimitError`` because the two demand opposite
    responses: a rate limit is temporary and worth falling back over, a bad key
    is permanent and must be surfaced to the user instead of silently hidden
    behind another provider.
    """

    code = "llm_auth_error"
    user_message = (
        "The model provider rejected the API key. Check the key for your "
        "configured LLM_PROVIDER in .env."
    )


class AllProvidersFailed(LLMError):
    """Every configured provider failed; carries what each one said."""

    code = "all_providers_failed"
    user_message = (
        "Every configured model provider failed. Check the execution log for "
        "what each one reported."
    )


class RateLimitError(AgentError):
    """A provider returned HTTP 429."""

    code = "rate_limit"
    user_message = "A provider rate limit was hit. Please wait and try again."

    def __init__(self, message: str = "", *, retry_after: float | None = None) -> None:
        super().__init__(message)
        self.retry_after = retry_after


class DeadlineExceeded(AgentError):
    """The overall pipeline deadline elapsed."""

    code = "deadline_exceeded"
    user_message = "The run took too long and was stopped."
