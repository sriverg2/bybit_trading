"""Notification rendering helpers kept separate from transport delivery."""

from __future__ import annotations

from collections.abc import Sequence

from app.db.models.decision import DecisionRecord
from app.db.models.paper import PaperPosition
from app.schemas.notification import (
    AlertSeverity,
    DailySummaryNotification,
    NotificationEventType,
    RenderedNotification,
    SystemAlertNotification,
)


def render_trade_update(
    message: str,
    *,
    delivery_key: str | None = None,
    decision_id: str | None = None,
    position_id: str | None = None,
) -> RenderedNotification:
    """Render a generic trade update notification."""

    return RenderedNotification(
        event_type=NotificationEventType.TRADE_UPDATE,
        text=_clean_text(message),
        delivery_key=delivery_key,
        decision_id=decision_id,
        position_id=position_id,
    )


def render_budget_alert(message: str, *, delivery_key: str | None = None) -> RenderedNotification:
    """Render a generic budget alert notification."""

    lines = [
        "BUDGET ALERT",
        _clean_text(message),
    ]
    return RenderedNotification(
        event_type=NotificationEventType.BUDGET_ALERT,
        text="\n".join(lines),
        delivery_key=delivery_key,
    )


def render_accepted_signal(decision: DecisionRecord) -> RenderedNotification:
    """Render one accepted signal notification."""

    leverage = decision.approved_leverage or decision.requested_leverage
    lines = [
        "ACCEPTED SIGNAL",
        f"Symbol: {decision.symbol}",
        f"Decision: {decision.decision_id}",
        f"Strategy: {decision.strategy}",
        f"Action: {decision.action}",
        f"Confidence: {_format_confidence(decision.confidence)}",
        f"Entry Zone: {_format_price(decision.entry_price_low)} - {_format_price(decision.entry_price_high)}",
        f"Stop Loss: {_format_price(decision.stop_loss)}",
        f"Take Profit: {_format_price(decision.take_profit)}",
        f"Leverage: {leverage}x",
        f"Summary: {_clean_text(decision.reason_summary)}",
    ]
    return RenderedNotification(
        event_type=NotificationEventType.ACCEPTED_SIGNAL,
        text="\n".join(lines),
        delivery_key=f"accepted-signal:{decision.decision_id}",
        decision_id=decision.decision_id,
    )


def render_rejected_signal(decision: DecisionRecord, reasons: Sequence[str]) -> RenderedNotification:
    """Render one rejected signal notification."""

    cleaned_reasons = [_clean_text(reason) for reason in reasons if _clean_text(reason)]
    lines = [
        "REJECTED SIGNAL",
        f"Symbol: {decision.symbol}",
        f"Decision: {decision.decision_id}",
        f"Strategy: {decision.strategy}",
        f"Action: {decision.action}",
        f"Confidence: {_format_confidence(decision.confidence)}",
        "Reasons:",
    ]
    for reason in cleaned_reasons or ["no executable signal"]:
        lines.append(f"- {reason}")
    lines.append(f"Summary: {_clean_text(decision.reason_summary)}")
    return RenderedNotification(
        event_type=NotificationEventType.REJECTED_SIGNAL,
        text="\n".join(lines),
        delivery_key=f"rejected-signal:{decision.decision_id}",
        decision_id=decision.decision_id,
    )


def render_position_opened(position: PaperPosition) -> RenderedNotification:
    """Render one position-opened notification."""

    lines = [
        "POSITION OPENED",
        f"Symbol: {position.symbol}",
        f"Position: {position.position_id}",
        f"Decision: {position.decision_id}",
        f"Side: {position.side.upper()}",
        f"Entry: {_format_price(position.entry_price)}",
        f"Stop Loss: {_format_price(position.stop_loss)}",
        f"Take Profit: {_format_price(position.take_profit)}",
        f"Quantity: {_format_quantity(position.quantity)}",
        f"Notional: {_format_money(position.notional)}",
        f"Leverage: {position.leverage}x",
    ]
    return RenderedNotification(
        event_type=NotificationEventType.POSITION_OPENED,
        text="\n".join(lines),
        delivery_key=f"position-opened:{position.position_id}",
        decision_id=position.decision_id,
        position_id=position.position_id,
    )


def render_position_closed(position: PaperPosition, *, reason: str | None = None) -> RenderedNotification:
    """Render one position-closed notification."""

    lines = [
        "POSITION CLOSED",
        f"Symbol: {position.symbol}",
        f"Position: {position.position_id}",
        f"Decision: {position.decision_id}",
        f"Side: {position.side.upper()}",
        f"Entry: {_format_price(position.entry_price)}",
        f"Exit: {_format_price(position.exit_price or 0.0)}",
        f"Quantity: {_format_quantity(position.quantity)}",
        f"Realized PnL: {_format_signed_money(position.realized_pnl)}",
    ]
    if reason:
        lines.append(f"Reason: {_clean_text(reason)}")
    return RenderedNotification(
        event_type=NotificationEventType.POSITION_CLOSED,
        text="\n".join(lines),
        delivery_key=f"position-closed:{position.position_id}",
        decision_id=position.decision_id,
        position_id=position.position_id,
    )


def render_daily_summary(summary: DailySummaryNotification) -> RenderedNotification:
    """Render one daily summary notification."""

    lines = [summary.headline or f"DAILY SUMMARY - {summary.summary_date.isoformat()}"]
    for section in summary.sections:
        lines.append("")
        lines.append(section.title)
        for item in section.items:
            lines.append(f"- {_clean_text(item.label)}: {_clean_text(item.value)}")
    return RenderedNotification(
        event_type=NotificationEventType.DAILY_SUMMARY,
        text="\n".join(lines),
        delivery_key=summary.delivery_key or f"daily-summary:{summary.summary_date.isoformat()}",
    )


def render_system_alert(alert: SystemAlertNotification) -> RenderedNotification:
    """Render one system alert notification."""

    lines = [
        f"SYSTEM ALERT [{alert.severity.upper()}]",
        f"Title: {_clean_text(alert.title)}",
        f"Message: {_clean_text(alert.body)}",
    ]
    for detail in alert.details:
        cleaned = _clean_text(detail)
        if cleaned:
            lines.append(f"- {cleaned}")
    return RenderedNotification(
        event_type=NotificationEventType.SYSTEM_ALERT,
        text="\n".join(lines),
        delivery_key=alert.delivery_key,
    )


def _clean_text(value: str) -> str:
    """Normalize arbitrary text into a single readable line."""

    return " ".join(value.split())


def _format_confidence(value: float) -> str:
    return f"{value * 100:.1f}%"


def _format_money(value: float) -> str:
    rendered = f"{value:,.2f}".rstrip("0").rstrip(".")
    return rendered or "0"


def _format_signed_money(value: float) -> str:
    prefix = "+" if value > 0 else ""
    return f"{prefix}{_format_money(value)}"


def _format_price(value: float) -> str:
    rendered = f"{value:,.4f}".rstrip("0").rstrip(".")
    return rendered or "0"


def _format_quantity(value: float) -> str:
    rendered = f"{value:,.8f}".rstrip("0").rstrip(".")
    return rendered or "0"
