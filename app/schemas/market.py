"""Schemas for normalized market data and deterministic feature summaries."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

MarketTimeframe = Literal["1h", "15m", "5m"]


class Candle(BaseModel):
    """Single OHLCV candle."""

    model_config = ConfigDict(extra="forbid")

    timestamp: datetime
    open: float = Field(gt=0.0)
    high: float = Field(gt=0.0)
    low: float = Field(gt=0.0)
    close: float = Field(gt=0.0)
    volume: float = Field(ge=0.0)


class MarketConnectionStatus(StrEnum):
    """Market collector connectivity states."""

    IDLE = "idle"
    CONNECTING = "connecting"
    CONNECTED = "connected"
    RECONNECTING = "reconnecting"
    STALE = "stale"
    STOPPED = "stopped"


class MarketTicker(BaseModel):
    """Normalized best-effort ticker snapshot for a symbol."""

    model_config = ConfigDict(extra="forbid")

    symbol: str
    last_price: float = Field(gt=0.0)
    mark_price: float | None = Field(default=None, gt=0.0)
    index_price: float | None = Field(default=None, gt=0.0)
    bid_price: float | None = Field(default=None, gt=0.0)
    ask_price: float | None = Field(default=None, gt=0.0)
    volume_24h: float = Field(ge=0.0)
    turnover_24h: float = Field(ge=0.0)
    open_interest: float | None = Field(default=None, ge=0.0)
    open_interest_value: float | None = Field(default=None, ge=0.0)
    funding_rate: float | None = None
    price_change_pct_24h: float | None = None
    timestamp: datetime


class TimeframeSnapshot(BaseModel):
    """Normalized candle window for a configured timeframe."""

    model_config = ConfigDict(extra="forbid")

    timeframe: MarketTimeframe
    candles: list[Candle] = Field(default_factory=list)
    updated_at: datetime | None = None
    freshness_seconds: int | None = Field(default=None, ge=0)
    is_stale: bool = False


class SymbolMarketSnapshot(BaseModel):
    """Normalized market snapshot exposed to downstream services."""

    model_config = ConfigDict(extra="forbid")

    symbol: str
    ticker: MarketTicker | None = None
    timeframes: dict[MarketTimeframe, TimeframeSnapshot]
    last_updated_at: datetime | None = None
    freshness_seconds: int | None = Field(default=None, ge=0)
    is_stale: bool = False
    is_ready: bool = False

    def candles_by_timeframe(self, limit: int | None = None) -> dict[MarketTimeframe, list[Candle]]:
        """Return candle windows keyed by timeframe."""

        return {
            timeframe: snapshot.candles[-limit:] if limit else list(snapshot.candles)
            for timeframe, snapshot in self.timeframes.items()
        }


class MarketCollectorStatus(BaseModel):
    """Collector status and freshness information for health/readiness."""

    model_config = ConfigDict(extra="forbid")

    connection_status: MarketConnectionStatus
    last_successful_message_at: datetime | None = None
    last_successful_message_age_seconds: int | None = Field(default=None, ge=0)
    last_snapshot_at: datetime | None = None
    last_snapshot_age_seconds: int | None = Field(default=None, ge=0)
    reconnect_count: int = Field(default=0, ge=0)
    stale: bool = False
    fresh_symbols: int = Field(default=0, ge=0)
    stale_symbols: int = Field(default=0, ge=0)
    ready_symbols: int = Field(default=0, ge=0)
    total_symbols: int = Field(default=0, ge=0)
    tracked_timeframes: list[MarketTimeframe] = Field(default_factory=list)
    enabled: bool = True


class MarketFreshnessStatus(BaseModel):
    """Current freshness view across the configured symbol universe."""

    model_config = ConfigDict(extra="forbid")

    checked_at: datetime
    last_snapshot_at: datetime | None = None
    global_stale: bool = False
    fresh_symbols: int = Field(default=0, ge=0)
    stale_symbols: int = Field(default=0, ge=0)
    ready_symbols: int = Field(default=0, ge=0)
    total_symbols: int = Field(default=0, ge=0)
    stale_symbol_names: list[str] = Field(default_factory=list)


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
