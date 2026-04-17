"""Schemas for provider calls and usage accounting."""

from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field


class AccountingSource(StrEnum):
    """Where a usage or cost figure came from."""

    PROVIDER = "provider"
    ESTIMATED = "estimated"
    UNAVAILABLE = "unavailable"


class ParseStatus(StrEnum):
    """Outcome of schema validation for a provider response."""

    NOT_ATTEMPTED = "not_attempted"
    PARSED = "parsed"
    PARSE_FAILED = "parse_failed"


class LLMUsage(BaseModel):
    """Tracked token and cost usage for one provider request."""

    model_config = ConfigDict(extra="forbid")

    prompt_tokens: int = Field(ge=0)
    prompt_tokens_source: AccountingSource = AccountingSource.UNAVAILABLE
    completion_tokens: int = Field(ge=0)
    completion_tokens_source: AccountingSource = AccountingSource.UNAVAILABLE
    total_cost_usd: float = Field(ge=0.0)
    total_cost_source: AccountingSource = AccountingSource.UNAVAILABLE
    latency_ms: int = Field(ge=0)
    raw_usage: dict[str, object] = Field(default_factory=dict)


class LLMProviderRequest(BaseModel):
    """Normalized provider input."""

    model_config = ConfigDict(extra="forbid")

    provider: str
    model: str
    purpose: str
    system_prompt: str
    user_prompt: str
    max_input_tokens: int = Field(ge=1)
    max_output_tokens: int = Field(ge=1)
    json_schema: dict[str, object] | None = None
    schema_name: str | None = Field(default=None, min_length=1, max_length=64)


class LLMProviderResponse(BaseModel):
    """Normalized provider output."""

    model_config = ConfigDict(extra="forbid")

    provider: str
    model: str
    content: str
    usage: LLMUsage
    response_id: str | None = None
    finish_reason: str | None = None
    raw_response: dict[str, object] = Field(default_factory=dict)
