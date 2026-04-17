"""Bybit V5 public market data adapter and normalization helpers."""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from enum import StrEnum
from typing import Any, Protocol

import httpx
from pydantic import BaseModel, ConfigDict

from app.core.config import MarketCollectorConfig
from app.schemas.market import Candle, MarketTicker, MarketTimeframe

LOGGER = logging.getLogger(__name__)

TIMEFRAME_TO_BYBIT_INTERVAL: dict[MarketTimeframe, str] = {
    "1h": "60",
    "15m": "15",
    "5m": "5",
}


def utc_now() -> datetime:
    """Return the current UTC timestamp."""

    return datetime.now(timezone.utc)


class MarketEventKind(StrEnum):
    """Internal normalized market event kinds."""

    COMMAND = "command"
    PONG = "pong"
    TICKER = "ticker"
    KLINE = "kline"


class MarketDataEvent(BaseModel):
    """Normalized event emitted by a market data adapter."""

    model_config = ConfigDict(extra="forbid")

    kind: MarketEventKind
    received_at: datetime
    symbol: str | None = None
    timeframe: MarketTimeframe | None = None
    ticker: MarketTicker | None = None
    candle: Candle | None = None


class MarketConnectionClosed(RuntimeError):
    """Raised when the underlying websocket is closed."""


class MarketDataConnection(Protocol):
    """Adapter-neutral websocket connection contract."""

    async def send_json(self, payload: dict[str, Any]) -> None:
        """Send a JSON-serializable payload."""

    async def recv(self) -> str:
        """Receive the next raw message."""

    async def close(self) -> None:
        """Close the connection."""


class MarketDataClient(Protocol):
    """Adapter-neutral contract consumed by the collector service."""

    async def connect(self) -> MarketDataConnection:
        """Connect to the upstream market data source."""

    def subscription_topics(self, symbols: list[str], timeframes: list[MarketTimeframe]) -> list[str]:
        """Return the upstream topics required for the configured universe."""

    async def bootstrap_candles(
        self,
        symbols: list[str],
        timeframes: list[MarketTimeframe],
        limit: int,
    ) -> dict[str, dict[MarketTimeframe, list[Candle]]]:
        """Fetch initial candle windows for configured symbols and timeframes."""

    def normalize_message(self, raw_message: str | bytes) -> list[MarketDataEvent]:
        """Normalize a raw upstream message into internal events."""


class BybitCommandResponse(BaseModel):
    """WebSocket command or ping/pong acknowledgement."""

    model_config = ConfigDict(extra="allow")

    success: bool | None = None
    op: str | None = None
    ret_msg: str | None = None
    type: str | None = None


class BybitTickerPayload(BaseModel):
    """Ticker payload for linear contracts."""

    model_config = ConfigDict(extra="allow")

    symbol: str
    lastPrice: str | None = None
    markPrice: str | None = None
    indexPrice: str | None = None
    bid1Price: str | None = None
    ask1Price: str | None = None
    volume24h: str | None = None
    turnover24h: str | None = None
    openInterest: str | None = None
    openInterestValue: str | None = None
    fundingRate: str | None = None
    price24hPcnt: str | None = None


class BybitTickerMessage(BaseModel):
    """Ticker stream envelope."""

    model_config = ConfigDict(extra="allow")

    topic: str
    type: str
    ts: int
    data: BybitTickerPayload


class BybitKlinePayload(BaseModel):
    """Kline payload for a single timeframe candle."""

    model_config = ConfigDict(extra="allow")

    start: int
    end: int
    interval: str
    open: str
    close: str
    high: str
    low: str
    volume: str
    turnover: str | None = None
    confirm: bool
    timestamp: int


class BybitKlineMessage(BaseModel):
    """Kline stream envelope."""

    model_config = ConfigDict(extra="allow")

    topic: str
    type: str
    ts: int
    data: list[BybitKlinePayload]


class BybitRestKlineResult(BaseModel):
    """REST kline payload body."""

    model_config = ConfigDict(extra="allow")

    symbol: str
    category: str
    list: list[list[str]]


class BybitRestKlineResponse(BaseModel):
    """REST kline response envelope."""

    model_config = ConfigDict(extra="allow")

    retCode: int
    retMsg: str
    result: BybitRestKlineResult


class WebSocketMarketConnection:
    """Small wrapper around the concrete websocket client."""

    def __init__(self, websocket: Any) -> None:
        self._websocket = websocket

    async def send_json(self, payload: dict[str, Any]) -> None:
        """Send a JSON message over the websocket."""

        await self._websocket.send(json.dumps(payload))

    async def recv(self) -> str:
        """Receive the next websocket message."""

        try:
            payload = await self._websocket.recv()
        except Exception as exc:  # pragma: no cover - depends on runtime websocket implementation
            raise MarketConnectionClosed(str(exc)) from exc
        if isinstance(payload, bytes):
            return payload.decode("utf-8")
        return payload

    async def close(self) -> None:
        """Close the websocket connection."""

        await self._websocket.close()


class BybitPublicMarketDataClient:
    """Bybit V5 public linear market data adapter."""

    def __init__(self, config: MarketCollectorConfig) -> None:
        self._config = config
        self._ticker_state: dict[str, dict[str, Any]] = {}

    async def connect(self) -> MarketDataConnection:
        """Open a Bybit public websocket connection."""

        import websockets

        websocket = await websockets.connect(
            self._config.resolved_websocket_url(),
            open_timeout=self._config.connect_timeout_seconds,
            close_timeout=self._config.connect_timeout_seconds,
            ping_interval=None,
            ping_timeout=None,
        )
        return WebSocketMarketConnection(websocket)

    def subscription_topics(self, symbols: list[str], timeframes: list[MarketTimeframe]) -> list[str]:
        """Build ticker and kline topics for the configured market universe."""

        topics = [f"tickers.{symbol}" for symbol in symbols]
        for timeframe in timeframes:
            interval = TIMEFRAME_TO_BYBIT_INTERVAL[timeframe]
            topics.extend(f"kline.{interval}.{symbol}" for symbol in symbols)
        return topics

    async def bootstrap_candles(
        self,
        symbols: list[str],
        timeframes: list[MarketTimeframe],
        limit: int,
    ) -> dict[str, dict[MarketTimeframe, list[Candle]]]:
        """Fetch recent historical candle windows for each configured timeframe."""

        if not self._config.bootstrap_history:
            return {symbol: {} for symbol in symbols}

        snapshots: dict[str, dict[MarketTimeframe, list[Candle]]] = {symbol: {} for symbol in symbols}
        timeout = httpx.Timeout(self._config.request_timeout_seconds)
        async with httpx.AsyncClient(base_url=self._config.resolved_rest_url(), timeout=timeout) as client:
            for symbol in symbols:
                for timeframe in timeframes:
                    snapshots[symbol][timeframe] = await self._fetch_recent_candles(client, symbol, timeframe, limit)
        return snapshots

    async def _fetch_recent_candles(
        self,
        client: httpx.AsyncClient,
        symbol: str,
        timeframe: MarketTimeframe,
        limit: int,
    ) -> list[Candle]:
        response = await client.get(
            "/v5/market/kline",
            params={
                "category": "linear",
                "symbol": symbol,
                "interval": TIMEFRAME_TO_BYBIT_INTERVAL[timeframe],
                "limit": limit,
            },
        )
        response.raise_for_status()
        envelope = BybitRestKlineResponse.model_validate(response.json())
        if envelope.retCode != 0:
            raise ValueError(f"Bybit REST error for {symbol} {timeframe}: {envelope.retMsg}")
        rows = list(reversed(envelope.result.list))
        return [self._rest_row_to_candle(row) for row in rows]

    def normalize_message(self, raw_message: str | bytes) -> list[MarketDataEvent]:
        """Normalize Bybit websocket messages into internal market events."""

        if isinstance(raw_message, bytes):
            raw_message = raw_message.decode("utf-8")
        payload = json.loads(raw_message)

        if payload.get("type") == "COMMAND_RESP":
            BybitCommandResponse.model_validate(payload)
            return [MarketDataEvent(kind=MarketEventKind.COMMAND, received_at=utc_now())]

        if "topic" not in payload:
            command = BybitCommandResponse.model_validate(payload)
            if command.op == "pong" or (command.op == "ping" and command.ret_msg == "pong"):
                return [MarketDataEvent(kind=MarketEventKind.PONG, received_at=utc_now())]
            return [MarketDataEvent(kind=MarketEventKind.COMMAND, received_at=utc_now())]

        topic = str(payload["topic"])
        if topic.startswith("tickers."):
            message = BybitTickerMessage.model_validate(payload)
            return [self._normalize_ticker_message(message)]
        if topic.startswith("kline."):
            message = BybitKlineMessage.model_validate(payload)
            return [self._normalize_kline_message(message, item) for item in message.data]

        LOGGER.debug("Ignoring unsupported Bybit topic %s", topic)
        return []

    def _normalize_ticker_message(self, message: BybitTickerMessage) -> MarketDataEvent:
        raw_payload = message.data.model_dump(exclude_none=True)
        cached_payload = self._ticker_state.get(message.data.symbol, {})
        merged_payload = {**cached_payload, **raw_payload}
        merged = BybitTickerPayload.model_validate(merged_payload)
        self._ticker_state[merged.symbol] = merged.model_dump(exclude_none=True)
        if merged.lastPrice is None:
            raise ValueError(f"Bybit ticker update missing lastPrice for {merged.symbol}")

        ticker = MarketTicker(
            symbol=merged.symbol,
            last_price=float(merged.lastPrice),
            mark_price=float(merged.markPrice) if merged.markPrice else None,
            index_price=float(merged.indexPrice) if merged.indexPrice else None,
            bid_price=float(merged.bid1Price) if merged.bid1Price else None,
            ask_price=float(merged.ask1Price) if merged.ask1Price else None,
            volume_24h=float(merged.volume24h or 0.0),
            turnover_24h=float(merged.turnover24h or 0.0),
            open_interest=float(merged.openInterest) if merged.openInterest else None,
            open_interest_value=float(merged.openInterestValue) if merged.openInterestValue else None,
            funding_rate=float(merged.fundingRate) if merged.fundingRate else None,
            price_change_pct_24h=float(merged.price24hPcnt) if merged.price24hPcnt else None,
            timestamp=datetime.fromtimestamp(message.ts / 1000, tz=timezone.utc),
        )
        return MarketDataEvent(
            kind=MarketEventKind.TICKER,
            symbol=ticker.symbol,
            ticker=ticker,
            received_at=ticker.timestamp,
        )

    def _normalize_kline_message(self, message: BybitKlineMessage, item: BybitKlinePayload) -> MarketDataEvent:
        timeframe = self._bybit_interval_to_timeframe(item.interval)
        candle = Candle(
            timestamp=datetime.fromtimestamp(item.start / 1000, tz=timezone.utc),
            open=float(item.open),
            high=float(item.high),
            low=float(item.low),
            close=float(item.close),
            volume=float(item.volume),
        )
        symbol = message.topic.split(".")[-1]
        return MarketDataEvent(
            kind=MarketEventKind.KLINE,
            symbol=symbol,
            timeframe=timeframe,
            candle=candle,
            received_at=datetime.fromtimestamp(message.ts / 1000, tz=timezone.utc),
        )

    def _rest_row_to_candle(self, row: list[str]) -> Candle:
        return Candle(
            timestamp=datetime.fromtimestamp(int(row[0]) / 1000, tz=timezone.utc),
            open=float(row[1]),
            high=float(row[2]),
            low=float(row[3]),
            close=float(row[4]),
            volume=float(row[5]),
        )

    def _bybit_interval_to_timeframe(self, interval: str) -> MarketTimeframe:
        for timeframe, bybit_interval in TIMEFRAME_TO_BYBIT_INTERVAL.items():
            if bybit_interval == interval:
                return timeframe
        raise ValueError(f"Unsupported Bybit interval: {interval}")
