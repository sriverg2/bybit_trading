"""Notifier orchestration with pluggable message sinks."""

from __future__ import annotations

import logging
import time
from collections import OrderedDict
from typing import Protocol

from app.core.metrics import NOTIFICATION_DELIVERIES_TOTAL, NOTIFICATION_DELIVERY_LATENCY_SECONDS
from app.db.models.decision import DecisionRecord
from app.db.models.paper import PaperPosition
from app.schemas.notification import DailySummaryNotification, NotificationEventType, RenderedNotification, SystemAlertNotification
from app.services.notification_templates import (
    render_accepted_signal,
    render_budget_alert,
    render_daily_summary,
    render_position_closed,
    render_position_opened,
    render_rejected_signal,
    render_system_alert,
    render_trade_update,
)

LOGGER = logging.getLogger(__name__)


class MessageSink(Protocol):
    """Minimal async transport interface for notifications."""

    transport_name: str

    async def send(self, notification: RenderedNotification) -> None:
        """Deliver a notification message."""


class NullMessageSink:
    """No-op sink used when Telegram is not configured."""

    transport_name = "null"

    async def send(self, notification: RenderedNotification) -> None:
        return None

    async def aclose(self) -> None:
        return None


class TelegramNotifierService:
    """Render notifications and deliver them through a configured message sink."""

    def __init__(
        self,
        sink: MessageSink | None = None,
        *,
        trade_updates_enabled: bool = True,
        budget_alerts_enabled: bool = True,
        daily_summaries_enabled: bool = True,
        system_alerts_enabled: bool = True,
        dedupe_cache_size: int = 1024,
    ) -> None:
        self._sink = sink or NullMessageSink()
        self._trade_updates_enabled = trade_updates_enabled
        self._budget_alerts_enabled = budget_alerts_enabled
        self._daily_summaries_enabled = daily_summaries_enabled
        self._system_alerts_enabled = system_alerts_enabled
        self._dedupe_cache_size = max(0, dedupe_cache_size)
        self._delivered_keys: OrderedDict[str, None] = OrderedDict()

    async def aclose(self) -> None:
        """Release sink-owned resources when supported."""

        if hasattr(self._sink, "aclose"):
            await self._sink.aclose()

    async def send_trade_update(
        self,
        message: str,
        *,
        delivery_key: str | None = None,
        decision_id: str | None = None,
        position_id: str | None = None,
    ) -> bool:
        """Emit a trade lifecycle notification."""

        return await self._deliver(
            render_trade_update(
                message,
                delivery_key=delivery_key,
                decision_id=decision_id,
                position_id=position_id,
            ),
            enabled=self._trade_updates_enabled,
        )

    async def send_budget_alert(self, message: str, *, delivery_key: str | None = None) -> bool:
        """Emit a budget-related notification."""

        return await self._deliver(
            render_budget_alert(message, delivery_key=delivery_key),
            enabled=self._budget_alerts_enabled,
        )

    async def send_accepted_signal(self, decision: DecisionRecord) -> bool:
        """Emit one accepted signal notification."""

        return await self._deliver(render_accepted_signal(decision), enabled=self._trade_updates_enabled)

    async def send_rejected_signal(self, decision: DecisionRecord, reasons: list[str]) -> bool:
        """Emit one rejected signal notification."""

        return await self._deliver(render_rejected_signal(decision, reasons), enabled=self._trade_updates_enabled)

    async def send_position_opened(self, position: PaperPosition) -> bool:
        """Emit one position-opened notification."""

        return await self._deliver(render_position_opened(position), enabled=self._trade_updates_enabled)

    async def send_position_closed(self, position: PaperPosition, *, reason: str | None = None) -> bool:
        """Emit one position-closed notification."""

        return await self._deliver(
            render_position_closed(position, reason=reason),
            enabled=self._trade_updates_enabled,
        )

    async def send_daily_summary(self, summary: DailySummaryNotification) -> bool:
        """Emit one daily summary notification."""

        return await self._deliver(render_daily_summary(summary), enabled=self._daily_summaries_enabled)

    async def send_system_alert(self, alert: SystemAlertNotification) -> bool:
        """Emit one system alert notification."""

        return await self._deliver(render_system_alert(alert), enabled=self._system_alerts_enabled)

    async def _deliver(self, notification: RenderedNotification, *, enabled: bool) -> bool:
        transport_name = getattr(self._sink, "transport_name", "unknown")
        if not enabled or transport_name == "null":
            self._record_outcome(notification.event_type, transport_name, "disabled", 0.0)
            return False

        if notification.delivery_key and notification.delivery_key in self._delivered_keys:
            LOGGER.info(
                "Skipping duplicate notification delivery",
                extra={
                    "transport": transport_name,
                    "event_type": notification.event_type.value,
                    "delivery_key": notification.delivery_key,
                    "decision_id": notification.decision_id,
                    "position_id": notification.position_id,
                },
            )
            self._record_outcome(notification.event_type, transport_name, "skipped_duplicate", 0.0)
            return True

        started = time.perf_counter()
        try:
            await self._sink.send(notification)
        except Exception as exc:
            latency_seconds = time.perf_counter() - started
            LOGGER.warning(
                "Notification delivery failed: %s",
                exc,
                extra={
                    "transport": transport_name,
                    "event_type": notification.event_type.value,
                    "delivery_key": notification.delivery_key,
                    "decision_id": notification.decision_id,
                    "position_id": notification.position_id,
                },
            )
            self._record_outcome(notification.event_type, transport_name, "failure", latency_seconds)
            return False

        if notification.delivery_key:
            self._remember_delivery_key(notification.delivery_key)

        latency_seconds = time.perf_counter() - started
        LOGGER.info(
            "Notification delivered",
            extra={
                "transport": transport_name,
                "event_type": notification.event_type.value,
                "delivery_key": notification.delivery_key,
                "decision_id": notification.decision_id,
                "position_id": notification.position_id,
            },
        )
        self._record_outcome(notification.event_type, transport_name, "success", latency_seconds)
        return True

    def _record_outcome(self, event_type: NotificationEventType, transport_name: str, outcome: str, latency_seconds: float) -> None:
        NOTIFICATION_DELIVERIES_TOTAL.labels(
            transport=transport_name,
            event_type=event_type.value,
            outcome=outcome,
        ).inc()
        NOTIFICATION_DELIVERY_LATENCY_SECONDS.labels(
            transport=transport_name,
            event_type=event_type.value,
        ).observe(max(0.0, latency_seconds))

    def _remember_delivery_key(self, delivery_key: str) -> None:
        if self._dedupe_cache_size == 0:
            return
        self._delivered_keys.pop(delivery_key, None)
        self._delivered_keys[delivery_key] = None
        while len(self._delivered_keys) > self._dedupe_cache_size:
            self._delivered_keys.popitem(last=False)
