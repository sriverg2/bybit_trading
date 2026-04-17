"""Telegram Bot API transport for notification delivery."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Iterable

import httpx

from app.core.config import TelegramTransportConfig
from app.core.metrics import NOTIFICATION_DELIVERY_RETRIES_TOTAL
from app.schemas.notification import RenderedNotification

LOGGER = logging.getLogger(__name__)
RETRYABLE_STATUS_CODES = frozenset({408, 429, 500, 502, 503, 504})


class TelegramDeliveryError(RuntimeError):
    """Raised when Telegram delivery fails after retries are exhausted."""

    def __init__(
        self,
        *,
        message: str,
        retryable: bool,
        status_code: int | None = None,
        error_code: str | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.retryable = retryable
        self.status_code = status_code
        self.error_code = error_code


class TelegramMessageSink:
    """Deliver rendered notifications through Telegram's sendMessage API."""

    transport_name = "telegram"

    def __init__(
        self,
        *,
        bot_token: str,
        chat_id: str,
        config: TelegramTransportConfig,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self._bot_token = bot_token
        self._chat_id = chat_id
        self._config = config
        self._owns_client = http_client is None
        self._http = http_client or httpx.AsyncClient(base_url=config.api_base_url.rstrip("/"))

    async def aclose(self) -> None:
        """Release transport-owned network resources."""

        if self._owns_client:
            await self._http.aclose()

    async def send(self, notification: RenderedNotification) -> None:
        """Deliver one rendered notification, splitting oversized payloads safely."""

        for chunk in self._split_message(notification.text):
            await self._send_chunk(notification=notification, chunk=chunk)

    async def _send_chunk(self, *, notification: RenderedNotification, chunk: str) -> None:
        last_error: TelegramDeliveryError | None = None

        for attempt in range(self._config.max_retries + 1):
            LOGGER.info(
                "Telegram notification send attempt",
                extra={
                    "transport": self.transport_name,
                    "event_type": notification.event_type.value,
                    "delivery_key": notification.delivery_key,
                    "decision_id": notification.decision_id,
                    "position_id": notification.position_id,
                    "attempt": attempt + 1,
                },
            )
            started = time.perf_counter()
            try:
                response = await self._http.post(
                    f"/bot{self._bot_token}/sendMessage",
                    json={"chat_id": self._chat_id, "text": chunk},
                    timeout=self._config.timeout_seconds,
                )
            except httpx.TimeoutException as exc:
                last_error = TelegramDeliveryError(
                    message="telegram request timed out",
                    retryable=True,
                    error_code="timeout",
                )
                if attempt < self._config.max_retries:
                    await self._before_retry(notification.event_type.value)
                    self._log_retry(last_error, notification, attempt + 1)
                    continue
                raise last_error from exc
            except httpx.HTTPError as exc:
                last_error = TelegramDeliveryError(
                    message="telegram transport error",
                    retryable=True,
                    error_code="transport_error",
                )
                if attempt < self._config.max_retries:
                    await self._before_retry(notification.event_type.value)
                    self._log_retry(last_error, notification, attempt + 1)
                    continue
                raise last_error from exc

            if response.status_code in RETRYABLE_STATUS_CODES and attempt < self._config.max_retries:
                retry_error = self._build_response_error(response)
                await self._before_retry(notification.event_type.value)
                self._log_retry(retry_error, notification, attempt + 1)
                continue

            if response.is_error:
                raise self._build_response_error(response)

            try:
                response_body = response.json()
            except ValueError as exc:
                raise TelegramDeliveryError(
                    message="telegram returned invalid JSON",
                    retryable=False,
                    error_code="invalid_response_json",
                ) from exc

            if not isinstance(response_body, dict) or response_body.get("ok") is not True:
                raise TelegramDeliveryError(
                    message=str(response_body.get("description") if isinstance(response_body, dict) else "telegram request failed"),
                    retryable=response.status_code in RETRYABLE_STATUS_CODES,
                    status_code=response.status_code,
                    error_code="telegram_error",
                )

            LOGGER.info(
                "Telegram notification delivered",
                extra={
                    "transport": self.transport_name,
                    "event_type": notification.event_type.value,
                    "delivery_key": notification.delivery_key,
                    "decision_id": notification.decision_id,
                    "position_id": notification.position_id,
                    "attempt": attempt + 1,
                    "latency_ms": max(0, int((time.perf_counter() - started) * 1000)),
                },
            )
            return

        if last_error is not None:
            raise last_error
        raise RuntimeError("unreachable")

    def _build_response_error(self, response: httpx.Response) -> TelegramDeliveryError:
        description = response.text
        error_code = "http_error"
        try:
            response_body = response.json()
        except ValueError:
            response_body = None

        if isinstance(response_body, dict):
            description = str(response_body.get("description") or description)
            if response_body.get("error_code") is not None:
                error_code = str(response_body.get("error_code"))

        return TelegramDeliveryError(
            message=description or "telegram request failed",
            retryable=response.status_code in RETRYABLE_STATUS_CODES,
            status_code=response.status_code,
            error_code=error_code,
        )

    async def _before_retry(self, event_type: str) -> None:
        NOTIFICATION_DELIVERY_RETRIES_TOTAL.labels(transport=self.transport_name, event_type=event_type).inc()
        await asyncio.sleep(self._config.retry_backoff_seconds)

    def _log_retry(self, error: TelegramDeliveryError, notification: RenderedNotification, attempt: int) -> None:
        LOGGER.warning(
            "Telegram notification attempt failed",
            extra={
                "transport": self.transport_name,
                "event_type": notification.event_type.value,
                "delivery_key": notification.delivery_key,
                "decision_id": notification.decision_id,
                "position_id": notification.position_id,
                "attempt": attempt,
                "status_code": error.status_code,
                "error_code": error.error_code,
                "retryable": error.retryable,
            },
        )

    def _split_message(self, message: str) -> list[str]:
        if len(message) <= self._config.max_message_length:
            return [message]

        chunks: list[str] = []
        current_lines: list[str] = []
        current_length = 0

        for line in message.splitlines():
            line_parts = self._split_line(line)
            for part in line_parts:
                separator_length = 1 if current_lines else 0
                next_length = current_length + separator_length + len(part)
                if current_lines and next_length > self._config.max_message_length:
                    chunks.append("\n".join(current_lines))
                    current_lines = [part]
                    current_length = len(part)
                    continue
                if current_lines:
                    current_lines.append(part)
                    current_length = next_length
                else:
                    current_lines = [part]
                    current_length = len(part)

        if current_lines:
            chunks.append("\n".join(current_lines))
        return chunks

    def _split_line(self, line: str) -> Iterable[str]:
        if len(line) <= self._config.max_message_length:
            return [line]

        parts: list[str] = []
        start = 0
        while start < len(line):
            parts.append(line[start : start + self._config.max_message_length])
            start += self._config.max_message_length
        return parts
