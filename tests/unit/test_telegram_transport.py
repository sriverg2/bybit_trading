from __future__ import annotations

import json

import httpx
import pytest

from app.core.config import TelegramTransportConfig
from app.schemas.notification import NotificationEventType, RenderedNotification
from app.services.telegram_transport import TelegramDeliveryError, TelegramMessageSink


@pytest.mark.asyncio
async def test_telegram_transport_retries_before_success() -> None:
    attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        payload = json.loads(request.content.decode("utf-8"))
        assert payload["chat_id"] == "chat-123"
        assert payload["text"] == "hello world"
        if attempts < 3:
            return httpx.Response(503, json={"ok": False, "description": "temporary outage"})
        return httpx.Response(200, json={"ok": True, "result": {"message_id": 1}})

    client = httpx.AsyncClient(
        base_url="https://api.telegram.org",
        transport=httpx.MockTransport(handler),
    )
    sink = TelegramMessageSink(
        bot_token="test-token",
        chat_id="chat-123",
        config=TelegramTransportConfig(max_retries=2, retry_backoff_seconds=0.001),
        http_client=client,
    )

    try:
        await sink.send(
            RenderedNotification(
                event_type=NotificationEventType.SYSTEM_ALERT,
                text="hello world",
                delivery_key="alert-1",
            )
        )
    finally:
        await client.aclose()

    assert attempts == 3


@pytest.mark.asyncio
async def test_telegram_transport_raises_after_retry_limit() -> None:
    attempts = 0

    def handler(_: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        return httpx.Response(500, json={"ok": False, "description": "server error"})

    client = httpx.AsyncClient(
        base_url="https://api.telegram.org",
        transport=httpx.MockTransport(handler),
    )
    sink = TelegramMessageSink(
        bot_token="test-token",
        chat_id="chat-123",
        config=TelegramTransportConfig(max_retries=2, retry_backoff_seconds=0.001),
        http_client=client,
    )

    try:
        with pytest.raises(TelegramDeliveryError) as exc_info:
            await sink.send(
                RenderedNotification(
                    event_type=NotificationEventType.SYSTEM_ALERT,
                    text="hello world",
                    delivery_key="alert-1",
                )
            )
    finally:
        await client.aclose()

    assert attempts == 3
    assert exc_info.value.status_code == 500


@pytest.mark.asyncio
async def test_telegram_transport_splits_oversized_messages() -> None:
    requests: list[dict[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(json.loads(request.content.decode("utf-8")))
        return httpx.Response(200, json={"ok": True, "result": {"message_id": len(requests)}})

    client = httpx.AsyncClient(
        base_url="https://api.telegram.org",
        transport=httpx.MockTransport(handler),
    )
    sink = TelegramMessageSink(
        bot_token="test-token",
        chat_id="chat-123",
        config=TelegramTransportConfig(max_message_length=256, max_retries=0),
        http_client=client,
    )

    try:
        await sink.send(
            RenderedNotification(
                event_type=NotificationEventType.DAILY_SUMMARY,
                text=f"{'A' * 100}\n{'B' * 300}",
                delivery_key="summary-1",
            )
        )
    finally:
        await client.aclose()

    assert len(requests) == 3
    assert requests[0]["text"] == "A" * 100
    assert requests[1]["text"] == "B" * 256
    assert requests[2]["text"] == "B" * 44
