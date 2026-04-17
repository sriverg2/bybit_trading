"""Schemas for market data and deterministic feature summaries."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class Candle(BaseModel):
    """Single OHLCV candle."""

    model_config = ConfigDict(extra="forbid")

    timestamp: datetime
    open: float = Field(gt=0.0)
    high: float = Field(gt=0.0)
    low: float = Field(gt=0.0)
    close: float = Field(gt=0.0)
    volume: float = Field(ge=0.0)


class TimeframeSummary(BaseModel):
    """Deterministic summary for a single timeframe."""

    timeframe: str
    latest_close: float = Field(gt=0.0)
    percent_change: float
    range_pct: float = Field(ge=0.0)
    realized_volatility_pct: float = Field(ge=0.0)
    average_volume: float = Field(ge=0.0)
    direction: str


class MarketSummary(BaseModel):
    """Structured market summary passed to the LLM."""

    symbol: str
    generated_at: datetime
    timeframes: dict[str, TimeframeSummary]
    volatility_bucket: str
    notes: list[str] = Field(default_factory=list)

