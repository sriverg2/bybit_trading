"""Telegram notifier skeleton with optional no-op behavior."""

from __future__ import annotations

from typing import Protocol


class MessageSink(Protocol):
    """Minimal async transport interface for notifications."""

    async def send(self, message: str) -> None:
        """Deliver a notification message."""


class NullMessageSink:
    """No-op sink used when Telegram is not configured."""

    async def send(self, message: str) -> None:
        return None


class TelegramNotifierService:
    """Compose lightweight notification messages."""

    def __init__(self, sink: MessageSink | None = None, *, enabled: bool = True) -> None:
        self._sink = sink or NullMessageSink()
        self._enabled = enabled

    async def send_trade_update(self, message: str) -> None:
        """Emit a trade lifecycle notification."""

        if self._enabled:
            await self._sink.send(message)

    async def send_budget_alert(self, message: str) -> None:
        """Emit a budget-related notification."""

        if self._enabled:
            await self._sink.send(message)

