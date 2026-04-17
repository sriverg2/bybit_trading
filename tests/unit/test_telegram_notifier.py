from __future__ import annotations

import pytest

from app.db.models.decision import DecisionRecord
from app.schemas.notification import NotificationEventType, RenderedNotification, SystemAlertNotification
from app.services.telegram_notifier import TelegramNotifierService
from app.services.telegram_transport import TelegramDeliveryError


class RecordingSink:
    transport_name = "recording"

    def __init__(self) -> None:
        self.notifications: list[RenderedNotification] = []

    async def send(self, notification: RenderedNotification) -> None:
        self.notifications.append(notification)

    async def aclose(self) -> None:
        return None


class FailingSink:
    transport_name = "telegram"

    async def send(self, notification: RenderedNotification) -> None:
        raise TelegramDeliveryError(message="telegram unavailable", retryable=True, status_code=503)

    async def aclose(self) -> None:
        return None


def _decision_record() -> DecisionRecord:
    return DecisionRecord(
        request_id="request-1",
        decision_id="decision-1",
        symbol="BTCUSDT",
        regime="trend_up",
        strategy="trend_breakout",
        action="enter_long",
        confidence=0.82,
        entry_price_low=101.5,
        entry_price_high=102.0,
        stop_loss=100.0,
        take_profit=106.0,
        requested_leverage=2,
        approved_leverage=2,
        risk_status="accepted",
        rejection_reasons=[],
        reason_summary="Breakout continuation.",
        prompt_version="v1",
        provider="mock",
        model_name="mock-model",
        raw_response={},
    )


@pytest.mark.asyncio
async def test_notifier_skips_duplicate_successful_deliveries() -> None:
    sink = RecordingSink()
    notifier = TelegramNotifierService(sink=sink)
    decision = _decision_record()

    first = await notifier.send_accepted_signal(decision)
    second = await notifier.send_accepted_signal(decision)

    assert first is True
    assert second is True
    assert len(sink.notifications) == 1
    assert sink.notifications[0].event_type == NotificationEventType.ACCEPTED_SIGNAL


@pytest.mark.asyncio
async def test_notifier_swallows_transport_failures() -> None:
    notifier = TelegramNotifierService(sink=FailingSink())

    delivered = await notifier.send_system_alert(
        SystemAlertNotification(
            title="Telegram unavailable",
            body="Notifications are temporarily failing.",
        )
    )

    assert delivered is False
