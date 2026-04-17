"""Persisted paper trading positions and events."""

from __future__ import annotations

from datetime import datetime
from uuid import uuid4

from sqlalchemy import Float, Index, Integer, JSON, String
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, utc_now


class PaperPosition(Base, TimestampMixin):
    """Paper trading position."""

    __tablename__ = "paper_positions"
    __table_args__ = (
        Index("ix_paper_positions_symbol_status", "symbol", "status"),
        Index("ix_paper_positions_status_created", "status", "created_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    position_id: Mapped[str] = mapped_column(String(36), unique=True, index=True, default=lambda: str(uuid4()))
    decision_id: Mapped[str] = mapped_column(String(36), index=True)
    symbol: Mapped[str] = mapped_column(String(32), index=True)
    side: Mapped[str] = mapped_column(String(8))
    status: Mapped[str] = mapped_column(String(16), default="open", index=True)
    entry_price: Mapped[float] = mapped_column(Float)
    stop_loss: Mapped[float] = mapped_column(Float)
    take_profit: Mapped[float] = mapped_column(Float)
    leverage: Mapped[int] = mapped_column(Integer)
    quantity: Mapped[float] = mapped_column(Float)
    notional: Mapped[float] = mapped_column(Float)
    realized_pnl: Mapped[float] = mapped_column(Float, default=0.0)
    exit_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    opened_at: Mapped[datetime] = mapped_column(default=utc_now)
    closed_at: Mapped[datetime | None] = mapped_column(nullable=True)


class PaperTradeEvent(Base, TimestampMixin):
    """Lifecycle event for a paper position."""

    __tablename__ = "paper_trade_events"
    __table_args__ = (Index("ix_paper_trade_events_position_created", "position_id", "created_at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    position_id: Mapped[str] = mapped_column(String(36), index=True)
    event_type: Mapped[str] = mapped_column(String(32))
    event_payload: Mapped[dict[str, object]] = mapped_column(JSON, default=dict)

