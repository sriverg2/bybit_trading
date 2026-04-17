"""Schemas for provider calls and usage accounting."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field


class LLMUsage(BaseModel):
    """Tracked token and cost usage for one provider request."""

    prompt_tokens: int = Field(ge=0)
    completion_tokens: int = Field(ge=0)
    total_cost_usd: float = Field(ge=0.0)
    latency_ms: int = Field(ge=0)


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


class LLMProviderResponse(BaseModel):
    """Normalized provider output."""

    provider: str
    model: str
    content: str
    usage: LLMUsage

