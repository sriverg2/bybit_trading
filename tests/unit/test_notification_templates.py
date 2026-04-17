from __future__ import annotations

from datetime import date

from app.db.models.decision import DecisionRecord
from app.db.models.paper import PaperPosition
from app.schemas.notification import AlertSeverity, DailySummaryItem, DailySummaryNotification, DailySummarySection, NotificationEventType, SystemAlertNotification
from app.services.notification_templates import (
    render_accepted_signal,
    render_daily_summary,
    render_position_closed,
    render_rejected_signal,
    render_system_alert,
)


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
        reason_summary="Breakout continuation with clean market structure.",
        prompt_version="v1",
        provider="mock",
        model_name="mock-model",
        raw_response={},
    )


def _closed_position() -> PaperPosition:
    return PaperPosition(
        position_id="position-1",
        decision_id="decision-1",
        symbol="BTCUSDT",
        side="long",
        status="closed",
        entry_price=101.75,
        stop_loss=100.0,
        take_profit=106.0,
        leverage=2,
        quantity=4.25,
        notional=432.4375,
        realized_pnl=11.6875,
        exit_price=104.5,
    )


def test_render_accepted_signal_contains_trade_context() -> None:
    rendered = render_accepted_signal(_decision_record())

    assert rendered.event_type == NotificationEventType.ACCEPTED_SIGNAL
    assert "ACCEPTED SIGNAL" in rendered.text
    assert "Symbol: BTCUSDT" in rendered.text
    assert "Decision: decision-1" in rendered.text
    assert "Leverage: 2x" in rendered.text
    assert "Summary: Breakout continuation with clean market structure." in rendered.text


def test_render_rejected_signal_lists_reasons() -> None:
    rendered = render_rejected_signal(_decision_record(), ["max open positions exceeded", "daily loss limit exceeded"])

    assert rendered.event_type == NotificationEventType.REJECTED_SIGNAL
    assert "REJECTED SIGNAL" in rendered.text
    assert "- max open positions exceeded" in rendered.text
    assert "- daily loss limit exceeded" in rendered.text


def test_render_position_closed_includes_realized_pnl() -> None:
    rendered = render_position_closed(_closed_position(), reason="take_profit")

    assert rendered.event_type == NotificationEventType.POSITION_CLOSED
    assert "POSITION CLOSED" in rendered.text
    assert "Realized PnL: +11.69" in rendered.text
    assert "Reason: take_profit" in rendered.text


def test_render_daily_summary_uses_sections() -> None:
    rendered = render_daily_summary(
        DailySummaryNotification(
            summary_date=date(2026, 4, 17),
            sections=[
                DailySummarySection(
                    title="Trading",
                    items=[
                        DailySummaryItem(label="Accepted signals", value="3"),
                        DailySummaryItem(label="Closed positions", value="1"),
                    ],
                )
            ],
        )
    )

    assert rendered.event_type == NotificationEventType.DAILY_SUMMARY
    assert "DAILY SUMMARY - 2026-04-17" in rendered.text
    assert "Trading" in rendered.text
    assert "- Accepted signals: 3" in rendered.text


def test_render_system_alert_includes_severity_and_details() -> None:
    rendered = render_system_alert(
        SystemAlertNotification(
            title="Market data stale",
            body="Collector heartbeat exceeded the configured stale threshold.",
            severity=AlertSeverity.CRITICAL,
            details=["Symbol feed lagging", "Decisioning should remain paused"],
        )
    )

    assert rendered.event_type == NotificationEventType.SYSTEM_ALERT
    assert "SYSTEM ALERT [CRITICAL]" in rendered.text
    assert "Title: Market data stale" in rendered.text
    assert "- Symbol feed lagging" in rendered.text
