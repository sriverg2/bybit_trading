"""Schemas for paper trading positions and lifecycle events."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel, Field


class PositionSide(StrEnum):
    LONG = "long"
    SHORT = "short"


class PositionStatus(StrEnum):
    OPEN = "open"
    CLOSED = "closed"


class PositionOpenRequest(BaseModel):
    """Deterministic position open request produced after risk validation."""

    decision_id: str
    symbol: str
    side: PositionSide
    entry_price: float = Field(gt=0.0)
    stop_loss: float = Field(gt=0.0)
    take_profit: float = Field(gt=0.0)
    leverage: int = Field(ge=1)
    quantity: float = Field(gt=0.0)
    notional: float = Field(gt=0.0)


class PositionCloseRequest(BaseModel):
    """Position close request."""

    exit_price: float = Field(gt=0.0)
    reason: str = Field(min_length=1, max_length=128)


class PositionSnapshot(BaseModel):
    """Serialized position state for API responses or notifications."""

    position_id: str
    decision_id: str
    symbol: str
    side: PositionSide
    status: PositionStatus
    entry_price: float
    stop_loss: float
    take_profit: float
    leverage: int
    quantity: float
    notional: float
    realized_pnl: float
    opened_at: datetime
    closed_at: datetime | None = None

