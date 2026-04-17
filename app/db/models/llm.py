"""Persisted LLM request logs, rollups, and provider credit snapshots."""

from __future__ import annotations

from datetime import datetime
from uuid import uuid4

from sqlalchemy import Boolean, DateTime, Float, Index, Integer, JSON, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin
from app.schemas.llm import AccountingSource


class LLMRequestLog(Base, TimestampMixin):
    """Tracked metadata for every model request."""

    __tablename__ = "llm_request_logs"
    __table_args__ = (
        Index("ix_llm_request_logs_provider_model_created", "provider", "model_name", "created_at"),
        Index("ix_llm_request_logs_decision_created", "decision_id", "created_at"),
        Index(
            "ix_llm_request_logs_provider_model_purpose_created",
            "provider",
            "model_name",
            "request_purpose",
            "created_at",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    request_id: Mapped[str] = mapped_column(String(36), unique=True, index=True, default=lambda: str(uuid4()))
    decision_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    provider: Mapped[str] = mapped_column(String(32), index=True)
    model_name: Mapped[str] = mapped_column(String(64))
    request_purpose: Mapped[str] = mapped_column(String(64))
    prompt_tokens: Mapped[int] = mapped_column(Integer)
    prompt_tokens_source: Mapped[str] = mapped_column(
        String(16),
        default=AccountingSource.UNAVAILABLE.value,
        nullable=False,
    )
    completion_tokens: Mapped[int] = mapped_column(Integer)
    completion_tokens_source: Mapped[str] = mapped_column(
        String(16),
        default=AccountingSource.UNAVAILABLE.value,
        nullable=False,
    )
    total_cost_usd: Mapped[float] = mapped_column(Float)
    total_cost_source: Mapped[str] = mapped_column(
        String(16),
        default=AccountingSource.UNAVAILABLE.value,
        nullable=False,
    )
    latency_ms: Mapped[int] = mapped_column(Integer)
    max_input_tokens: Mapped[int] = mapped_column(Integer)
    max_output_tokens: Mapped[int] = mapped_column(Integer)
    success: Mapped[bool] = mapped_column(Boolean, default=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    raw_response: Mapped[dict[str, object]] = mapped_column(JSON, default=dict)


class LLMUsageAggregate(Base, TimestampMixin):
    """Materialized usage totals for one provider/model/purpose and time window."""

    __tablename__ = "llm_usage_aggregates"
    __table_args__ = (
        UniqueConstraint(
            "period_kind",
            "window_start",
            "provider",
            "model_name",
            "request_purpose",
        ),
        Index(
            "ix_llm_usage_aggregates_period_window_provider",
            "period_kind",
            "window_start",
            "provider",
        ),
        Index(
            "ix_llm_usage_aggregates_period_window_provider_model",
            "period_kind",
            "window_start",
            "provider",
            "model_name",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    period_kind: Mapped[str] = mapped_column(String(16), nullable=False)
    window_start: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    window_end: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    provider: Mapped[str] = mapped_column(String(32), nullable=False)
    model_name: Mapped[str] = mapped_column(String(64), nullable=False)
    request_purpose: Mapped[str] = mapped_column(String(64), nullable=False)
    request_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    success_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    failure_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    prompt_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    completion_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    total_cost_usd: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    provider_cost_usd: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    estimated_cost_usd: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    provider_cost_request_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    estimated_cost_request_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    unavailable_cost_request_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)


class ProviderCreditSnapshot(Base, TimestampMixin):
    """Recorded provider credit poll result."""

    __tablename__ = "provider_credit_snapshots"
    __table_args__ = (
        Index("ix_provider_credit_snapshots_provider_created", "provider", "created_at"),
        Index("ix_provider_credit_snapshots_provider_success_created", "provider", "success", "created_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    provider: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    total_credits_usd: Mapped[float | None] = mapped_column(Float, nullable=True)
    total_usage_usd: Mapped[float | None] = mapped_column(Float, nullable=True)
    remaining_credits_usd: Mapped[float | None] = mapped_column(Float, nullable=True)
    latency_ms: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    success: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    raw_payload: Mapped[dict[str, object]] = mapped_column(JSON, default=dict)
