"""Schemas for cost policy, aggregation, and provider credits."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field


class ProviderCreditBalance(BaseModel):
    """Normalized provider credit balance snapshot."""

    model_config = ConfigDict(extra="forbid")

    provider: str
    total_credits_usd: float = Field(ge=0.0)
    total_usage_usd: float = Field(ge=0.0)
    remaining_credits_usd: float = Field(ge=0.0)
    latency_ms: int = Field(ge=0)
    raw_payload: dict[str, object] = Field(default_factory=dict)
