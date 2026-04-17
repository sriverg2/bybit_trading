"""Persisted trade decisions."""

from __future__ import annotations

from uuid import uuid4

from sqlalchemy import Float, Index, Integer, JSON, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin


class DecisionRecord(Base, TimestampMixin):
    """Persisted candidate decision produced by the LLM."""

    __tablename__ = "decision_records"
    __table_args__ = (
        Index("ix_decision_records_symbol_created", "symbol", "created_at"),
        Index("ix_decision_records_risk_status_created", "risk_status", "created_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    decision_id: Mapped[str] = mapped_column(String(36), unique=True, index=True, default=lambda: str(uuid4()))
    request_id: Mapped[str] = mapped_column(String(36), unique=True, index=True)
    symbol: Mapped[str] = mapped_column(String(32), index=True)
    regime: Mapped[str] = mapped_column(String(32))
    strategy: Mapped[str] = mapped_column(String(32))
    action: Mapped[str] = mapped_column(String(32))
    confidence: Mapped[float] = mapped_column(Float)
    entry_price_low: Mapped[float] = mapped_column(Float)
    entry_price_high: Mapped[float] = mapped_column(Float)
    stop_loss: Mapped[float] = mapped_column(Float)
    take_profit: Mapped[float] = mapped_column(Float)
    requested_leverage: Mapped[int] = mapped_column(Integer)
    approved_leverage: Mapped[int | None] = mapped_column(Integer, nullable=True)
    risk_status: Mapped[str] = mapped_column(String(16), default="pending", index=True)
    rejection_reasons: Mapped[list[str]] = mapped_column(JSON, default=list)
    reason_summary: Mapped[str] = mapped_column(Text)
    prompt_version: Mapped[str] = mapped_column(String(128))
    provider: Mapped[str] = mapped_column(String(32))
    model_name: Mapped[str] = mapped_column(String(64))
    raw_response: Mapped[dict[str, object]] = mapped_column(JSON, default=dict)

