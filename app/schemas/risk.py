"""Schemas for deterministic risk checks."""

from __future__ import annotations

from pydantic import BaseModel, Field


class RiskContext(BaseModel):
    """Current portfolio context used for deterministic validation."""

    equity: float = Field(gt=0.0)
    daily_realized_pnl: float = 0.0
    open_positions: int = Field(default=0, ge=0)
    open_positions_for_symbol: int = Field(default=0, ge=0)
    allowed_symbols: list[str] = Field(default_factory=list)


class RiskEvaluation(BaseModel):
    """Risk validation result."""

    accepted: bool
    actionable: bool
    reasons: list[str] = Field(default_factory=list)
    risk_reward_ratio: float | None = None
    stop_distance_pct: float | None = None
    approved_leverage: int | None = None
