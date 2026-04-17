"""Schemas for outbound notification rendering and delivery."""

from __future__ import annotations

from datetime import date
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field


class NotificationEventType(StrEnum):
    """Supported outbound notification categories."""

    TRADE_UPDATE = "trade_update"
    BUDGET_ALERT = "budget_alert"
    ACCEPTED_SIGNAL = "accepted_signal"
    REJECTED_SIGNAL = "rejected_signal"
    POSITION_OPENED = "position_opened"
    POSITION_CLOSED = "position_closed"
    DAILY_SUMMARY = "daily_summary"
    SYSTEM_ALERT = "system_alert"


class AlertSeverity(StrEnum):
    """System alert severity levels."""

    INFO = "info"
    WARNING = "warning"
    CRITICAL = "critical"


class RenderedNotification(BaseModel):
    """A rendered notification ready for transport delivery."""

    model_config = ConfigDict(extra="forbid")

    event_type: NotificationEventType
    text: str = Field(min_length=1, max_length=32_768)
    delivery_key: str | None = Field(default=None, max_length=256)
    decision_id: str | None = Field(default=None, max_length=64)
    position_id: str | None = Field(default=None, max_length=64)


class DailySummaryItem(BaseModel):
    """One labeled value within a daily summary section."""

    model_config = ConfigDict(extra="forbid")

    label: str = Field(min_length=1, max_length=64)
    value: str = Field(min_length=1, max_length=256)


class DailySummarySection(BaseModel):
    """A titled section within a daily summary message."""

    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1, max_length=64)
    items: list[DailySummaryItem] = Field(min_length=1)


class DailySummaryNotification(BaseModel):
    """Structured data for one daily summary notification."""

    model_config = ConfigDict(extra="forbid")

    summary_date: date
    headline: str | None = Field(default=None, max_length=128)
    sections: list[DailySummarySection] = Field(min_length=1)
    delivery_key: str | None = Field(default=None, max_length=256)


class SystemAlertNotification(BaseModel):
    """Structured data for one system alert notification."""

    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1, max_length=128)
    body: str = Field(min_length=1, max_length=1024)
    severity: AlertSeverity = AlertSeverity.WARNING
    details: list[str] = Field(default_factory=list)
    delivery_key: str | None = Field(default=None, max_length=256)
