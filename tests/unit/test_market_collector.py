from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta, timezone

import pytest

from app.core.config import MarketCollectorConfig, RuntimeStateConfig
from app.schemas.health import HealthStatus
from app.schemas.market import MarketConnectionStatus
from app.services.bybit_market import BybitPublicMarketDataClient, MarketDataEvent, MarketEventKind
from app.services.market_collector import MarketCollectorService
from app.services.runtime_state import InMemoryRuntimeStateBackend, RuntimeStateStore


def test_bybit_payloads_normalize_into_internal_market_events() -> None:
    client = BybitPublicMarketDataClient(MarketCollectorConfig(bootstrap_history=False))

    ticker_snapshot = client.normalize_message(
        json.dumps(
            {
                "topic": "tickers.BTCUSDT",
                "type": "snapshot",
                "ts": 1713340800000,
                "data": {
                    "symbol": "BTCUSDT",
                    "lastPrice": "64123.5",
                    "markPrice": "64120.1",
                    "indexPrice": "64110.0",
                    "bid1Price": "64123.4",
                    "ask1Price": "64123.6",
                    "volume24h": "1000.5",
                    "turnover24h": "64123500",
                    "openInterest": "125.5",
                    "openInterestValue": "8050000",
                    "fundingRate": "0.0001",
                    "price24hPcnt": "0.0125",
                },
            }
        )
    )
    assert len(ticker_snapshot) == 1
    assert ticker_snapshot[0].kind == MarketEventKind.TICKER
    assert ticker_snapshot[0].ticker is not None
    assert ticker_snapshot[0].ticker.last_price == 64123.5
    assert ticker_snapshot[0].ticker.mark_price == 64120.1

    ticker_delta = client.normalize_message(
        json.dumps(
            {
                "topic": "tickers.BTCUSDT",
                "type": "delta",
                "ts": 1713340860000,
                "data": {
                    "symbol": "BTCUSDT",
                    "lastPrice": "64130.0",
                    "bid1Price": "64129.9",
                },
            }
        )
    )
    assert ticker_delta[0].ticker is not None
    assert ticker_delta[0].ticker.last_price == 64130.0
    assert ticker_delta[0].ticker.mark_price == 64120.1

    kline_events = client.normalize_message(
        json.dumps(
            {
                "topic": "kline.5.BTCUSDT",
                "type": "snapshot",
                "ts": 1713341100000,
                "data": [
                    {
                        "start": 1713340800000,
                        "end": 1713341099999,
                        "interval": "5",
                        "open": "64000",
                        "close": "64100",
                        "high": "64110",
                        "low": "63950",
                        "volume": "12.5",
                        "turnover": "800000",
                        "confirm": False,
                        "timestamp": 1713341099000,
                    }
                ],
            }
        )
    )
    assert len(kline_events) == 1
    assert kline_events[0].kind == MarketEventKind.KLINE
    assert kline_events[0].timeframe == "5m"
    assert kline_events[0].candle is not None
    assert kline_events[0].candle.timestamp == datetime(2024, 4, 17, 8, 0, tzinfo=timezone.utc)
    assert kline_events[0].candle.close == 64100.0


def test_market_collector_builds_ready_normalized_snapshots() -> None:
    service = MarketCollectorService(
        symbols=["BTCUSDT"],
        timeframes=["1h", "15m", "5m"],
        config=MarketCollectorConfig(enabled=True, bootstrap_history=False),
    )
    base_time = datetime(2026, 4, 17, 12, 0, tzinfo=timezone.utc)

    service.ingest_event(
        MarketDataEvent(
            kind=MarketEventKind.TICKER,
            symbol="BTCUSDT",
            received_at=base_time,
            ticker=BybitPublicMarketDataClient(MarketCollectorConfig()).normalize_message(
                json.dumps(
                    {
                        "topic": "tickers.BTCUSDT",
                        "type": "snapshot",
                        "ts": int(base_time.timestamp() * 1000),
                        "data": {
                            "symbol": "BTCUSDT",
                            "lastPrice": "65000",
                            "markPrice": "64995",
                            "indexPrice": "64990",
                            "bid1Price": "64999",
                            "ask1Price": "65001",
                            "volume24h": "1000",
                            "turnover24h": "65000000",
                        },
                    }
                )
            )[0].ticker,
        )
    )

    for index, timeframe in enumerate(("1h", "15m", "5m"), start=1):
        first_candle_time = base_time - timedelta(minutes=index * 10)
        second_candle_time = first_candle_time + timedelta(minutes=5)
        service.ingest_event(_build_candle_event("BTCUSDT", timeframe, first_candle_time, 65000 + index, base_time))
        service.ingest_event(_build_candle_event("BTCUSDT", timeframe, second_candle_time, 65100 + index, base_time))

    updated_candle_time = base_time - timedelta(minutes=30)
    service.ingest_event(_build_candle_event("BTCUSDT", "5m", updated_candle_time, 65250, base_time))

    snapshot = service.get_snapshot("BTCUSDT")
    assert snapshot is not None
    assert snapshot.is_ready is True
    assert snapshot.ticker is not None
    assert snapshot.ticker.last_price == 65000.0
    assert len(snapshot.timeframes["5m"].candles) == 2
    assert snapshot.timeframes["5m"].candles[0].close == 65250.0
    assert service.get_candles("BTCUSDT", "15m", limit=1)[0].close == 65102.0


def test_market_collector_marks_snapshots_stale_after_threshold() -> None:
    config = MarketCollectorConfig(enabled=True, bootstrap_history=False, stale_after_seconds=30, ping_timeout_seconds=5)
    service = MarketCollectorService(symbols=["BTCUSDT"], timeframes=["5m"], config=config)
    event_time = datetime(2026, 4, 17, 12, 0, tzinfo=timezone.utc)

    service.ingest_event(_build_candle_event("BTCUSDT", "5m", event_time, 64000, event_time))

    status = service.status(now=event_time + timedelta(seconds=31))
    assert status.stale is True
    assert status.stale_symbols == 1
    assert status.fresh_symbols == 0
    assert status.last_snapshot_age_seconds == 31
    assert service.health(now=event_time + timedelta(seconds=31)).status == HealthStatus.DEGRADED


def test_market_collector_publishes_runtime_freshness_markers() -> None:
    clock = MutableClock(datetime(2026, 4, 17, 12, 0, tzinfo=timezone.utc))
    runtime_state = RuntimeStateStore(
        InMemoryRuntimeStateBackend(clock=clock),
        RuntimeStateConfig(freshness_marker_ttl_seconds=10, symbol_marker_ttl_seconds=12),
        clock=clock,
    )
    service = MarketCollectorService(
        symbols=["BTCUSDT"],
        timeframes=["5m"],
        config=MarketCollectorConfig(enabled=True, bootstrap_history=False),
        runtime_state=runtime_state,
    )
    event_time = clock()

    service.ingest_event(_build_candle_event("BTCUSDT", "5m", event_time, 64000, event_time))

    latest_marker = runtime_state.get_latest_market_snapshot()
    symbol_marker = runtime_state.get_symbol_market_snapshot("BTCUSDT")
    snapshot_ready = runtime_state.get_symbol_marker("BTCUSDT", "snapshot_ready")
    assert latest_marker is not None
    assert latest_marker.observed_at == event_time
    assert symbol_marker is not None
    assert symbol_marker.observed_at == event_time
    assert snapshot_ready is not None
    assert snapshot_ready.value is False

    clock.advance(seconds=11)
    assert runtime_state.get_latest_market_snapshot() is None
    assert runtime_state.get_symbol_market_snapshot("BTCUSDT") is None
    assert runtime_state.get_symbol_marker("BTCUSDT", "snapshot_ready") is not None

    clock.advance(seconds=2)
    assert runtime_state.get_symbol_marker("BTCUSDT", "snapshot_ready") is None


@pytest.mark.asyncio
async def test_market_collector_reconnects_after_heartbeat_timeout() -> None:
    first_connection = FakeConnection()
    second_connection = FakeConnection()
    client = FakeMarketDataClient([first_connection, second_connection])
    config = MarketCollectorConfig(
        enabled=True,
        bootstrap_history=False,
        ping_interval_seconds=0,
        ping_timeout_seconds=0,
        stale_after_seconds=1,
        reconnect_base_seconds=0.01,
        reconnect_max_seconds=0.01,
        read_timeout_seconds=0.01,
    )
    service = MarketCollectorService(symbols=["BTCUSDT"], timeframes=["5m"], config=config, client=client)

    await service.start()
    try:
        await _wait_for(lambda: client.connect_calls >= 2)
    finally:
        await service.stop()

    assert client.connect_calls >= 2
    assert first_connection.sent[0] == {"op": "subscribe", "args": ["fake-topic"]}
    assert {"op": "ping"} in first_connection.sent
    assert first_connection.closed is True
    assert service.status().connection_status == MarketConnectionStatus.STOPPED


def _build_candle_event(
    symbol: str,
    timeframe: str,
    candle_time: datetime,
    close: float,
    received_at: datetime,
) -> MarketDataEvent:
    return MarketDataEvent(
        kind=MarketEventKind.KLINE,
        symbol=symbol,
        timeframe=timeframe,
        received_at=received_at,
        candle=BybitPublicMarketDataClient(MarketCollectorConfig()).normalize_message(
            json.dumps(
                {
                    "topic": f"kline.{_interval_for(timeframe)}.{symbol}",
                    "type": "snapshot",
                    "ts": int(received_at.timestamp() * 1000),
                    "data": [
                        {
                            "start": int(candle_time.timestamp() * 1000),
                            "end": int((candle_time + timedelta(minutes=5)).timestamp() * 1000) - 1,
                            "interval": _interval_for(timeframe),
                            "open": str(close - 10),
                            "close": str(close),
                            "high": str(close + 5),
                            "low": str(close - 15),
                            "volume": "10",
                            "turnover": "650000",
                            "confirm": True,
                            "timestamp": int(received_at.timestamp() * 1000),
                        }
                    ],
                }
            )
        )[0].candle,
    )


def _interval_for(timeframe: str) -> str:
    return {"1h": "60", "15m": "15", "5m": "5"}[timeframe]


class FakeConnection:
    def __init__(self) -> None:
        self.sent: list[dict[str, object]] = []
        self.closed = False

    async def send_json(self, payload: dict[str, object]) -> None:
        self.sent.append(payload)

    async def recv(self) -> str:
        await asyncio.Future()
        raise AssertionError("unreachable")

    async def close(self) -> None:
        self.closed = True


class FakeMarketDataClient:
    def __init__(self, connections: list[FakeConnection]) -> None:
        self._connections = connections
        self.connect_calls = 0

    async def connect(self) -> FakeConnection:
        connection = self._connections[min(self.connect_calls, len(self._connections) - 1)]
        self.connect_calls += 1
        return connection

    def subscription_topics(self, symbols: list[str], timeframes: list[str]) -> list[str]:
        return ["fake-topic"]

    async def bootstrap_candles(self, symbols, timeframes, limit):
        return {symbol: {} for symbol in symbols}

    def normalize_message(self, raw_message: str | bytes):
        return []


async def _wait_for(predicate, timeout: float = 0.5) -> None:
    deadline = asyncio.get_running_loop().time() + timeout
    while asyncio.get_running_loop().time() < deadline:
        if predicate():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("condition not met before timeout")


class MutableClock:
    def __init__(self, start: datetime) -> None:
        self.current = start

    def __call__(self) -> datetime:
        return self.current

    def advance(self, **kwargs: int) -> None:
        self.current += timedelta(**kwargs)
