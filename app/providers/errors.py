"""Structured provider-side error types."""

from __future__ import annotations


class LLMProviderError(RuntimeError):
    """Normalized exception raised by provider transports."""

    def __init__(
        self,
        *,
        provider: str,
        model: str,
        message: str,
        retryable: bool,
        status_code: int | None = None,
        error_code: str | None = None,
        raw_error: dict[str, object] | None = None,
        latency_ms: int | None = None,
    ) -> None:
        super().__init__(message)
        self.provider = provider
        self.model = model
        self.message = message
        self.retryable = retryable
        self.status_code = status_code
        self.error_code = error_code
        self.raw_error = raw_error or {}
        self.latency_ms = latency_ms or 0

