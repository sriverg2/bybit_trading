"""Decision and regime schemas for strict JSON model outputs."""

from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, model_validator


class Regime(StrEnum):
    TREND_UP = "trend_up"
    TREND_DOWN = "trend_down"
    RANGE = "range"
    HIGH_VOLATILITY = "high_volatility"
    UNCLEAR = "unclear"


class Strategy(StrEnum):
    TREND_BREAKOUT = "trend_breakout"
    TREND_PULLBACK = "trend_pullback"
    RANGE_REVERSION = "range_reversion"
    NO_TRADE = "no_trade"


class Action(StrEnum):
    ENTER_LONG = "enter_long"
    ENTER_SHORT = "enter_short"
    NO_TRADE = "no_trade"


class RegimeClassification(BaseModel):
    """Validated LLM regime classification output."""

    model_config = ConfigDict(extra="forbid")

    symbol: str = Field(min_length=1, max_length=32)
    regime: Regime
    confidence: float = Field(ge=0.0, le=1.0)
    reason_summary: str = Field(min_length=1, max_length=512)


class DecisionCandidate(BaseModel):
    """Validated LLM trade decision output."""

    model_config = ConfigDict(extra="forbid")

    symbol: str = Field(min_length=1, max_length=32)
    regime: Regime
    strategy: Strategy
    action: Action
    confidence: float = Field(ge=0.0, le=1.0)
    entry_zone: tuple[float, float]
    stop_loss: float = Field(gt=0.0)
    take_profit: float = Field(gt=0.0)
    requested_leverage: int = Field(ge=0, le=25)
    reason_summary: str = Field(min_length=1, max_length=512)

    @property
    def entry_midpoint(self) -> float:
        """Return the midpoint of the suggested entry zone."""

        return (self.entry_zone[0] + self.entry_zone[1]) / 2

    @model_validator(mode="after")
    def validate_trade_logic(self) -> "DecisionCandidate":
        """Enforce deterministic constraints on trade geometry."""

        low, high = self.entry_zone
        if low <= 0 or high <= 0 or low > high:
            raise ValueError("entry_zone must contain positive ascending prices")

        if self.action == Action.NO_TRADE:
            if self.strategy != Strategy.NO_TRADE:
                raise ValueError("no_trade action must pair with no_trade strategy")
            if self.requested_leverage != 0:
                raise ValueError("no_trade action must request zero leverage")
            return self

        if self.requested_leverage < 1:
            raise ValueError("trade entries must request leverage of at least 1")

        if self.action == Action.ENTER_LONG:
            if self.stop_loss >= low:
                raise ValueError("long stop_loss must sit below the entry zone")
            if self.take_profit <= high:
                raise ValueError("long take_profit must sit above the entry zone")

        if self.action == Action.ENTER_SHORT:
            if self.stop_loss <= high:
                raise ValueError("short stop_loss must sit above the entry zone")
            if self.take_profit >= low:
                raise ValueError("short take_profit must sit below the entry zone")

        return self

