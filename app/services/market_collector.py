"""Market collector service with Bybit websocket ingestion and normalized snapshots."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from threading import RLock

from app.core.config import MarketCollectorConfig
from app.schemas.health import HealthStatus, ServiceHealth
from app.schemas.market import (
    Candle,
    MarketCollectorStatus,
    MarketConnectionStatus,
    MarketFreshnessStatus,
    MarketTimeframe,
    MarketTicker,
    SymbolMarketSnapshot,
    TimeframeSnapshot,
)
from app.services.bybit_market import (
    BybitPublicMarketDataClient,
    MarketConnectionClosed,
    MarketDataClient,
    MarketDataEvent,
    MarketEventKind,
)
from app.services.runtime_state import RuntimeStateError, RuntimeStateStore

LOGGER = logging.getLogger(__name__)
MIN_READY_CANDLES = 2


def utc_now() -> datetime:
    """Return the current UTC timestamp."""

    return datetime.now(timezone.utc)


class StaleConnectionError(RuntimeError):
    """Raised when the websocket stops delivering timely data."""


@dataclass
class MutableTimeframeState:
    """Mutable timeframe state stored inside the in-memory snapshot repository."""

    candles: list[Candle] = field(default_factory=list)
    updated_at: datetime | None = None


@dataclass
class MutableSymbolState:
    """Mutable symbol snapshot state."""

    ticker: MarketTicker | None = None
    timeframes: dict[MarketTimeframe, MutableTimeframeState] = field(default_factory=dict)


class InMemoryMarketSnapshotStore:
    """Thread-safe store for normalized market snapshots."""

    def __init__(
        self,
        symbols: list[str],
        timeframes: list[MarketTimeframe],
        history_limit: int,
        stale_after: timedelta,
    ) -> None:
        self._symbols = list(symbols)
        self._timeframes = list(timeframes)
        self._history_limit = history_limit
        self._stale_after = stale_after
        self._lock = RLock()
        self._last_snapshot_at: datetime | None = None
        self._state: dict[str, MutableSymbolState] = {
            symbol: MutableSymbolState(
                timeframes={timeframe: MutableTimeframeState() for timeframe in self._timeframes}
            )
            for symbol in self._symbols
        }

    def apply_bootstrap(
        self,
        symbol: str,
        timeframe: MarketTimeframe,
        candles: list[Candle],
        updated_at: datetime | None = None,
    ) -> None:
        """Store bootstrapped historical candles."""

        with self._lock:
            state = self._state[symbol].timeframes[timeframe]
            state.candles = list(candles[-self._history_limit :])
            state.updated_at = updated_at or utc_now()
            self._last_snapshot_at = max(filter(None, (self._last_snapshot_at, state.updated_at)), default=None)

    def apply_event(self, event: MarketDataEvent) -> None:
        """Apply a normalized market event to the snapshot store."""

        if event.symbol is None:
            return

        with self._lock:
            state = self._state[event.symbol]
            if event.kind == MarketEventKind.TICKER and event.ticker is not None:
                state.ticker = event.ticker
                self._last_snapshot_at = max(
                    filter(None, (self._last_snapshot_at, event.received_at)),
                    default=event.received_at,
                )
                return

            if event.kind == MarketEventKind.KLINE and event.timeframe and event.candle is not None:
                timeframe_state = state.timeframes[event.timeframe]
                self._upsert_candle(timeframe_state.candles, event.candle)
                timeframe_state.updated_at = event.received_at
                self._last_snapshot_at = max(
                    filter(None, (self._last_snapshot_at, event.received_at)),
                    default=event.received_at,
                )

    def last_snapshot_at(self) -> datetime | None:
        """Return the timestamp of the most recent normalized market update."""

        with self._lock:
            return self._last_snapshot_at

    def get_candles(
        self,
        symbol: str,
        timeframe: MarketTimeframe,
        limit: int | None = None,
    ) -> list[Candle]:
        """Return normalized candles for a symbol/timeframe."""

        with self._lock:
            candles = list(self._state[symbol].timeframes[timeframe].candles)
        return candles[-limit:] if limit else candles

    def get_snapshot(self, symbol: str, now: datetime | None = None) -> SymbolMarketSnapshot | None:
        """Return a normalized symbol snapshot."""

        moment = now or utc_now()
        with self._lock:
            state = self._state.get(symbol)
            if state is None:
                return None

            timeframes: dict[MarketTimeframe, TimeframeSnapshot] = {}
            update_times: list[datetime] = []
            for timeframe in self._timeframes:
                timeframe_state = state.timeframes[timeframe]
                freshness_seconds = self._age_seconds(timeframe_state.updated_at, moment)
                snapshot = TimeframeSnapshot(
                    timeframe=timeframe,
                    candles=list(timeframe_state.candles),
                    updated_at=timeframe_state.updated_at,
                    freshness_seconds=freshness_seconds,
                    is_stale=freshness_seconds is None or freshness_seconds > self._stale_after.total_seconds(),
                )
                timeframes[timeframe] = snapshot
                if timeframe_state.updated_at is not None:
                    update_times.append(timeframe_state.updated_at)

            ticker = state.ticker
            if ticker is not None:
                update_times.append(ticker.timestamp)

            last_updated_at = max(update_times) if update_times else None
            freshness_seconds = self._age_seconds(last_updated_at, moment)
            is_ready = ticker is not None and all(
                len(snapshot.candles) >= MIN_READY_CANDLES for snapshot in timeframes.values()
            )
            is_stale = freshness_seconds is None or freshness_seconds > self._stale_after.total_seconds()
            return SymbolMarketSnapshot(
                symbol=symbol,
                ticker=ticker,
                timeframes=timeframes,
                last_updated_at=last_updated_at,
                freshness_seconds=freshness_seconds,
                is_stale=is_stale,
                is_ready=is_ready,
            )

    def ready_symbols(self, now: datetime | None = None) -> int:
        """Return the number of symbols with complete normalized snapshots."""

        moment = now or utc_now()
        return sum(1 for symbol in self._symbols if (snapshot := self.get_snapshot(symbol, moment)) and snapshot.is_ready)

    def _upsert_candle(self, candles: list[Candle], candle: Candle) -> None:
        for index, existing in enumerate(candles):
            if existing.timestamp == candle.timestamp:
                candles[index] = candle
                break
        else:
            candles.append(candle)
            candles.sort(key=lambda item: item.timestamp)
        if len(candles) > self._history_limit:
            del candles[: len(candles) - self._history_limit]

    def _age_seconds(self, timestamp: datetime | None, now: datetime) -> int | None:
        if timestamp is None:
            return None
        return max(0, int((now - timestamp).total_seconds()))


class MarketCollectorService:
    """Collect normalized public market data for configured symbols and timeframes."""

    def __init__(
        self,
        symbols: list[str],
        timeframes: list[MarketTimeframe],
        config: MarketCollectorConfig | None = None,
        client: MarketDataClient | None = None,
        runtime_state: RuntimeStateStore | None = None,
    ) -> None:
        self._symbols = list(symbols)
        self._timeframes = list(dict.fromkeys(timeframes))
        self._config = config or MarketCollectorConfig()
        self._client = client or BybitPublicMarketDataClient(self._config)
        self._runtime_state = runtime_state
        self._stale_after = timedelta(seconds=self._config.stale_after_seconds)
        self._store = InMemoryMarketSnapshotStore(
            symbols=self._symbols,
            timeframes=self._timeframes,
            history_limit=self._config.candle_history_limit,
            stale_after=self._stale_after,
        )
        self._topics = self._client.subscription_topics(self._symbols, self._timeframes)
        self._state_lock = RLock()
        self._task: asyncio.Task[None] | None = None
        self._last_successful_message_at: datetime | None = None
        self._connected_at: datetime | None = None
        self._reconnect_count = 0
        self._connection_status = MarketConnectionStatus.IDLE

    async def start(self) -> None:
        """Start the background collector task."""

        if not self._config.enabled:
            self._publish_service_state("disabled")
            return
        if self._task is not None:
            return
        self._set_connection_status(MarketConnectionStatus.CONNECTING)
        self._task = asyncio.create_task(self._run(), name="market-collector")

    async def stop(self) -> None:
        """Stop the background collector task."""

        task = self._task
        self._task = None
        if task is None:
            self._set_connection_status(MarketConnectionStatus.STOPPED)
            return
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
        self._set_connection_status(MarketConnectionStatus.STOPPED)

    def ingest_event(self, event: MarketDataEvent) -> None:
        """Apply a normalized market event and update freshness tracking."""

        with self._state_lock:
            self._last_successful_message_at = event.received_at
        if event.kind in {MarketEventKind.TICKER, MarketEventKind.KLINE}:
            self._store.apply_event(event)
            self._publish_market_runtime_state(event)

    def get_candles(self, symbol: str, timeframe: MarketTimeframe, limit: int | None = None) -> list[Candle]:
        """Return normalized candles for downstream services."""

        return self._store.get_candles(symbol, timeframe, limit)

    def get_snapshot(self, symbol: str, now: datetime | None = None) -> SymbolMarketSnapshot | None:
        """Return the normalized snapshot for a configured symbol."""

        return self._store.get_snapshot(symbol, now)

    def get_all_snapshots(self, now: datetime | None = None) -> dict[str, SymbolMarketSnapshot]:
        """Return normalized snapshots for the full configured symbol universe."""

        snapshots: dict[str, SymbolMarketSnapshot] = {}
        moment = now or utc_now()
        for symbol in self._symbols:
            snapshot = self._store.get_snapshot(symbol, moment)
            if snapshot is not None:
                snapshots[symbol] = snapshot
        return snapshots

    def status(self, now: datetime | None = None) -> MarketCollectorStatus:
        """Return collector connection and freshness state."""

        moment = now or utc_now()
        with self._state_lock:
            last_message_at = self._last_successful_message_at
            connected_at = self._connected_at
            reconnect_count = self._reconnect_count
            connection_status = self._connection_status
        last_snapshot_at = self._store.last_snapshot_at()
        last_message_age = self._age_seconds(last_message_at, moment)
        last_snapshot_age = self._age_seconds(last_snapshot_at, moment)
        stale = False
        if self._config.enabled:
            baseline_age = self._age_seconds(self._latest_timestamp(last_message_at, connected_at), moment)
            if baseline_age is None and connection_status not in {
                MarketConnectionStatus.IDLE,
                MarketConnectionStatus.CONNECTING,
            }:
                stale = True
            elif baseline_age is not None and baseline_age > self._config.stale_after_seconds:
                stale = True
            elif last_snapshot_age is not None and last_snapshot_age > self._config.stale_after_seconds:
                stale = True

        fresh_symbols = 0
        stale_symbols = 0
        for symbol in self._symbols:
            snapshot = self._store.get_snapshot(symbol, moment)
            if snapshot is None or snapshot.is_stale:
                stale_symbols += 1
            else:
                fresh_symbols += 1

        return MarketCollectorStatus(
            connection_status=connection_status,
            last_successful_message_at=last_message_at,
            last_successful_message_age_seconds=last_message_age,
            last_snapshot_at=last_snapshot_at,
            last_snapshot_age_seconds=last_snapshot_age,
            reconnect_count=reconnect_count,
            stale=stale,
            fresh_symbols=fresh_symbols,
            stale_symbols=stale_symbols,
            ready_symbols=self._store.ready_symbols(moment),
            total_symbols=len(self._symbols),
            tracked_timeframes=list(self._timeframes),
            enabled=self._config.enabled,
        )

    def freshness(self, now: datetime | None = None) -> MarketFreshnessStatus:
        """Return a freshness view across the configured symbol universe."""

        moment = now or utc_now()
        stale_symbol_names: list[str] = []
        fresh_symbols = 0
        ready_symbols = 0
        for symbol in self._symbols:
            snapshot = self._store.get_snapshot(symbol, moment)
            if snapshot is not None and snapshot.is_ready:
                ready_symbols += 1
            if snapshot is None or snapshot.is_stale:
                stale_symbol_names.append(symbol)
            else:
                fresh_symbols += 1

        return MarketFreshnessStatus(
            checked_at=moment,
            last_snapshot_at=self._store.last_snapshot_at(),
            global_stale=self.status(moment).stale or bool(stale_symbol_names),
            fresh_symbols=fresh_symbols,
            stale_symbols=len(stale_symbol_names),
            ready_symbols=ready_symbols,
            total_symbols=len(self._symbols),
            stale_symbol_names=stale_symbol_names,
        )

    def health(self, now: datetime | None = None) -> ServiceHealth:
        """Return market collector health information for readiness checks."""

        status = self.status(now)
        if not status.enabled:
            health_status = HealthStatus.OK
        elif status.connection_status == MarketConnectionStatus.CONNECTED and not status.stale:
            health_status = HealthStatus.OK
        elif status.connection_status in {MarketConnectionStatus.CONNECTING, MarketConnectionStatus.RECONNECTING}:
            health_status = HealthStatus.DEGRADED
        else:
            health_status = HealthStatus.DEGRADED if status.last_snapshot_at is not None else HealthStatus.DOWN

        return ServiceHealth(
            name="market_collector",
            status=health_status,
            details={
                "connection_status": status.connection_status.value,
                "enabled": status.enabled,
                "stale": status.stale,
                "last_successful_message_age_seconds": (
                    status.last_successful_message_age_seconds
                    if status.last_successful_message_age_seconds is not None
                    else -1
                ),
                "last_snapshot_age_seconds": (
                    status.last_snapshot_age_seconds if status.last_snapshot_age_seconds is not None else -1
                ),
                "reconnect_count": status.reconnect_count,
                "fresh_symbols": status.fresh_symbols,
                "stale_symbols": status.stale_symbols,
                "ready_symbols": status.ready_symbols,
                "total_symbols": status.total_symbols,
                "tracked_timeframes": ",".join(status.tracked_timeframes),
            },
        )

    async def _run(self) -> None:
        first_attempt = True
        if self._config.bootstrap_history:
            await self._bootstrap_history()

        while True:
            connection = None
            try:
                self._set_connection_status(
                    MarketConnectionStatus.CONNECTING if first_attempt else MarketConnectionStatus.RECONNECTING
                )
                connection = await self._client.connect()
                self._mark_connected()
                await connection.send_json({"op": "subscribe", "args": self._topics})
                await self._consume_connection(connection)
                raise MarketConnectionClosed("market websocket closed")
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self._register_reconnect(exc)
                await asyncio.sleep(self._reconnect_delay())
                first_attempt = False
            finally:
                if connection is not None:
                    with contextlib.suppress(Exception):
                        await connection.close()

    async def _bootstrap_history(self) -> None:
        try:
            snapshots = await self._client.bootstrap_candles(
                self._symbols,
                self._timeframes,
                self._config.candle_history_limit,
            )
        except Exception as exc:
            LOGGER.warning("Market bootstrap failed: %s", exc)
            return

        snapshot_time = utc_now()
        for symbol, candles_by_timeframe in snapshots.items():
            for timeframe, candles in candles_by_timeframe.items():
                self._store.apply_bootstrap(symbol, timeframe, candles, updated_at=snapshot_time)

        if any(candles_by_timeframe for candles_by_timeframe in snapshots.values()):
            with self._state_lock:
                self._last_successful_message_at = snapshot_time
            self._publish_bootstrap_runtime_state(snapshot_time)

    async def _consume_connection(self, connection) -> None:
        ping_interval = timedelta(seconds=self._config.ping_interval_seconds)
        ping_timeout = timedelta(seconds=self._config.ping_timeout_seconds)
        next_ping_at = utc_now() + ping_interval
        pong_deadline: datetime | None = None

        while True:
            now = utc_now()
            if pong_deadline is not None and now >= pong_deadline:
                raise StaleConnectionError("Bybit websocket pong timeout")
            if self._message_stale(now):
                raise StaleConnectionError("Bybit websocket has gone stale")
            if now >= next_ping_at:
                await connection.send_json({"op": "ping"})
                pong_deadline = now + ping_timeout
                next_ping_at = now + ping_interval

            try:
                raw_message = await asyncio.wait_for(connection.recv(), timeout=self._wait_timeout(next_ping_at, now))
            except asyncio.TimeoutError:
                continue

            try:
                events = self._client.normalize_message(raw_message)
            except Exception as exc:
                LOGGER.warning("Market collector failed to normalize upstream payload: %s", exc)
                continue

            for event in events:
                self.ingest_event(event)
                if event.kind == MarketEventKind.PONG:
                    pong_deadline = None

    def _wait_timeout(self, next_ping_at: datetime, now: datetime) -> float:
        ping_wait = max((next_ping_at - now).total_seconds(), 0.1)
        return min(self._config.read_timeout_seconds, ping_wait)

    def _message_stale(self, now: datetime) -> bool:
        with self._state_lock:
            baseline = self._latest_timestamp(self._last_successful_message_at, self._connected_at)
        if baseline is None:
            return False
        return now - baseline > self._stale_after

    def _mark_connected(self) -> None:
        with self._state_lock:
            self._connected_at = utc_now()
            self._connection_status = MarketConnectionStatus.CONNECTED
        self._publish_service_state(MarketConnectionStatus.CONNECTED.value)

    def _register_reconnect(self, exc: Exception) -> None:
        with self._state_lock:
            self._reconnect_count += 1
            self._connection_status = MarketConnectionStatus.RECONNECTING
        self._publish_service_state(MarketConnectionStatus.RECONNECTING.value)
        LOGGER.warning("Market collector reconnect scheduled: %s", exc)

    def _reconnect_delay(self) -> float:
        with self._state_lock:
            reconnect_count = self._reconnect_count
        delay = self._config.reconnect_base_seconds * (2 ** max(reconnect_count - 1, 0))
        return min(delay, self._config.reconnect_max_seconds)

    def _set_connection_status(self, status: MarketConnectionStatus) -> None:
        with self._state_lock:
            self._connection_status = status
        self._publish_service_state(status.value)

    def _publish_market_runtime_state(self, event: MarketDataEvent) -> None:
        if self._runtime_state is None or event.symbol is None:
            return

        snapshot = self._store.get_snapshot(event.symbol, event.received_at)
        if snapshot is None:
            return

        try:
            self._runtime_state.mark_latest_market_snapshot(event.received_at)
            self._runtime_state.mark_symbol_market_snapshot(event.symbol, event.received_at)
            self._runtime_state.set_symbol_marker(
                event.symbol,
                "snapshot_ready",
                value=snapshot.is_ready,
                observed_at=event.received_at,
            )
        except RuntimeStateError as exc:
            LOGGER.warning("Market collector could not publish runtime freshness for %s: %s", event.symbol, exc)

    def _publish_bootstrap_runtime_state(self, snapshot_time: datetime) -> None:
        if self._runtime_state is None:
            return

        try:
            self._runtime_state.mark_latest_market_snapshot(snapshot_time)
            for symbol in self._symbols:
                snapshot = self._store.get_snapshot(symbol, snapshot_time)
                if snapshot is None or snapshot.last_updated_at is None:
                    continue
                self._runtime_state.mark_symbol_market_snapshot(symbol, snapshot.last_updated_at)
                self._runtime_state.set_symbol_marker(
                    symbol,
                    "snapshot_ready",
                    value=snapshot.is_ready,
                    observed_at=snapshot.last_updated_at,
                )
        except RuntimeStateError as exc:
            LOGGER.warning("Market collector could not publish bootstrap runtime freshness: %s", exc)

    def _publish_service_state(self, status: str) -> None:
        if self._runtime_state is None:
            return

        with self._state_lock:
            reconnect_count = self._reconnect_count
            connection_status = self._connection_status.value
        try:
            self._runtime_state.set_service_state(
                "market_collector",
                status=status,
                details={
                    "enabled": self._config.enabled,
                    "reconnect_count": reconnect_count,
                    "tracked_symbols": len(self._symbols),
                    "tracked_timeframes": len(self._timeframes),
                    "connection_status": connection_status,
                },
            )
        except RuntimeStateError as exc:
            LOGGER.warning("Market collector could not publish service state %s: %s", status, exc)

    def _age_seconds(self, timestamp: datetime | None, now: datetime) -> int | None:
        if timestamp is None:
            return None
        return max(0, int((now - timestamp).total_seconds()))

    def _latest_timestamp(self, *timestamps: datetime | None) -> datetime | None:
        valid_timestamps = [timestamp for timestamp in timestamps if timestamp is not None]
        return max(valid_timestamps) if valid_timestamps else None
