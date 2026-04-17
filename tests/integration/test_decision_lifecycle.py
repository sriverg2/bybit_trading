from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.db.models.decision import DecisionRecord
from app.db.models.paper import PaperPosition
from app.schemas.notification import NotificationEventType, RenderedNotification
from app.providers.mock import MockLLMProvider
from app.schemas.market import Candle, SymbolMarketSnapshot, TimeframeSnapshot
from app.schemas.risk import RiskContext
from app.services.decision_engine import DecisionEngineService
from app.services.decision_lifecycle import DecisionLifecycleService
from app.services.feature_engine import FeatureEngineService
from app.services.paper_executor import PaperExecutorService
from app.services.risk_guard import RiskGuardService
from app.services.supervisor import SupervisorService
from app.services.telegram_notifier import TelegramNotifierService


class RecordingSink:
    transport_name = "recording"

    def __init__(self) -> None:
        self.notifications: list[RenderedNotification] = []

    async def send(self, notification: RenderedNotification) -> None:
        self.notifications.append(notification)

    async def aclose(self) -> None:
        return None


async def test_decision_lifecycle_opens_position_when_risk_accepts(test_settings, db_session) -> None:
    now = datetime.now(timezone.utc)
    candles = [
        Candle(timestamp=now - timedelta(minutes=15), open=100, high=101, low=99, close=100, volume=10),
        Candle(timestamp=now, open=100, high=103, low=99.5, close=102, volume=12),
    ]
    market_summary = FeatureEngineService().build_market_summary(
        "BTCUSDT",
        {"15m": candles, "1h": candles, "5m": candles},
    )
    provider = MockLLMProvider(
        {
            "trade_decision": {
                "symbol": "BTCUSDT",
                "regime": "trend_up",
                "strategy": "trend_breakout",
                "action": "enter_long",
                "confidence": 0.8,
                "entry_zone": [101.5, 102.0],
                "stop_loss": 100.0,
                "take_profit": 106.0,
                "requested_leverage": 2,
                "reason_summary": "Breakout continuation.",
            }
        }
    )
    sink = RecordingSink()
    lifecycle = DecisionLifecycleService(
        decision_engine=DecisionEngineService(test_settings, provider),
        risk_guard=RiskGuardService(test_settings.runtime.risk, test_settings.runtime.trading.symbols),
        paper_executor=PaperExecutorService(test_settings.runtime.risk),
        supervisor=SupervisorService(),
        notifier=TelegramNotifierService(sink=sink),
    )

    result = await lifecycle.evaluate_symbol(
        session=db_session,
        market_summary=market_summary,
        risk_context=RiskContext(equity=10_000, allowed_symbols=["BTCUSDT"]),
    )

    assert result.risk_accepted is True
    assert result.position_id is not None
    assert db_session.query(DecisionRecord).count() == 1
    assert db_session.query(PaperPosition).count() == 1
    assert [notification.event_type for notification in sink.notifications] == [
        NotificationEventType.ACCEPTED_SIGNAL,
        NotificationEventType.POSITION_OPENED,
    ]
    assert "ACCEPTED SIGNAL" in sink.notifications[0].text
    assert "POSITION OPENED" in sink.notifications[1].text


async def test_decision_lifecycle_notifies_on_rejected_signal(test_settings, db_session) -> None:
    now = datetime.now(timezone.utc)
    candles = [
        Candle(timestamp=now - timedelta(minutes=15), open=100, high=101, low=99, close=100, volume=10),
        Candle(timestamp=now, open=100, high=103, low=99.5, close=102, volume=12),
    ]
    market_summary = FeatureEngineService().build_market_summary(
        "BTCUSDT",
        {"15m": candles, "1h": candles, "5m": candles},
    )
    provider = MockLLMProvider(
        {
            "trade_decision": {
                "symbol": "BTCUSDT",
                "regime": "trend_up",
                "strategy": "trend_breakout",
                "action": "enter_long",
                "confidence": 0.8,
                "entry_zone": [101.5, 102.0],
                "stop_loss": 100.0,
                "take_profit": 106.0,
                "requested_leverage": 2,
                "reason_summary": "Breakout continuation.",
            }
        }
    )
    sink = RecordingSink()
    lifecycle = DecisionLifecycleService(
        decision_engine=DecisionEngineService(test_settings, provider),
        risk_guard=RiskGuardService(test_settings.runtime.risk, test_settings.runtime.trading.symbols),
        paper_executor=PaperExecutorService(test_settings.runtime.risk),
        supervisor=SupervisorService(),
        notifier=TelegramNotifierService(sink=sink),
    )

    result = await lifecycle.evaluate_symbol(
        session=db_session,
        market_summary=market_summary,
        risk_context=RiskContext(equity=10_000, allowed_symbols=["BTCUSDT"], open_positions=3),
    )

    assert result.risk_accepted is False
    assert result.position_id is None
    assert db_session.query(DecisionRecord).count() == 1
    assert db_session.query(PaperPosition).count() == 0
    assert [notification.event_type for notification in sink.notifications] == [NotificationEventType.REJECTED_SIGNAL]
    assert "REJECTED SIGNAL" in sink.notifications[0].text


async def test_decision_lifecycle_skips_symbol_when_lock_is_held(test_settings, db_session) -> None:
    now = datetime.now(timezone.utc)
    candles = [
        Candle(timestamp=now - timedelta(minutes=15), open=100, high=101, low=99, close=100, volume=10),
        Candle(timestamp=now, open=100, high=103, low=99.5, close=102, volume=12),
    ]
    market_summary = FeatureEngineService().build_market_summary(
        "BTCUSDT",
        {"15m": candles, "1h": candles, "5m": candles},
    )
    provider = MockLLMProvider(
        {
            "trade_decision": {
                "symbol": "BTCUSDT",
                "regime": "trend_up",
                "strategy": "trend_breakout",
                "action": "enter_long",
                "confidence": 0.8,
                "entry_zone": [101.5, 102.0],
                "stop_loss": 100.0,
                "take_profit": 106.0,
                "requested_leverage": 2,
                "reason_summary": "Breakout continuation.",
            }
        }
    )
    sink = RecordingSink()
    supervisor = SupervisorService()
    decision_lock = supervisor.try_acquire_symbol_decision_lock("BTCUSDT")
    assert decision_lock is not None
    lifecycle = DecisionLifecycleService(
        decision_engine=DecisionEngineService(test_settings, provider),
        risk_guard=RiskGuardService(test_settings.runtime.risk, test_settings.runtime.trading.symbols),
        paper_executor=PaperExecutorService(test_settings.runtime.risk),
        supervisor=supervisor,
        notifier=TelegramNotifierService(sink=sink),
    )

    try:
        result = await lifecycle.evaluate_symbol(
            session=db_session,
            market_summary=market_summary,
            risk_context=RiskContext(equity=10_000, allowed_symbols=["BTCUSDT"]),
        )
    finally:
        supervisor.release_symbol_decision_lock(decision_lock)

    assert result.risk_accepted is False
    assert result.decision_id == "symbol_locked"
    assert result.reasons == ["BTCUSDT decision already in progress"]
    assert db_session.query(DecisionRecord).count() == 0
    assert db_session.query(PaperPosition).count() == 0
    assert sink.notifications == []


async def test_decision_lifecycle_blocks_stale_market_snapshot(test_settings, db_session) -> None:
    now = datetime.now(timezone.utc)
    candles = [
        Candle(timestamp=now - timedelta(minutes=15), open=100, high=101, low=99, close=100, volume=10),
        Candle(timestamp=now, open=100, high=103, low=99.5, close=102, volume=12),
    ]
    market_summary = FeatureEngineService().build_market_summary(
        "BTCUSDT",
        {"15m": candles, "1h": candles, "5m": candles},
    )
    provider = MockLLMProvider(
        {
            "trade_decision": {
                "symbol": "BTCUSDT",
                "regime": "trend_up",
                "strategy": "trend_breakout",
                "action": "enter_long",
                "confidence": 0.8,
                "entry_zone": [101.5, 102.0],
                "stop_loss": 100.0,
                "take_profit": 106.0,
                "requested_leverage": 2,
                "reason_summary": "Breakout continuation.",
            }
        }
    )
    sink = RecordingSink()
    lifecycle = DecisionLifecycleService(
        decision_engine=DecisionEngineService(test_settings, provider),
        risk_guard=RiskGuardService(test_settings.runtime.risk, test_settings.runtime.trading.symbols),
        paper_executor=PaperExecutorService(test_settings.runtime.risk),
        supervisor=SupervisorService(),
        notifier=TelegramNotifierService(sink=sink),
    )
    stale_snapshot = SymbolMarketSnapshot(
        symbol="BTCUSDT",
        ticker=None,
        timeframes={
            "15m": TimeframeSnapshot(timeframe="15m", candles=candles, updated_at=now, freshness_seconds=120, is_stale=True),
            "1h": TimeframeSnapshot(timeframe="1h", candles=candles, updated_at=now, freshness_seconds=120, is_stale=True),
            "5m": TimeframeSnapshot(timeframe="5m", candles=candles, updated_at=now, freshness_seconds=120, is_stale=True),
        },
        last_updated_at=now,
        freshness_seconds=120,
        is_stale=True,
        is_ready=True,
    )

    result = await lifecycle.evaluate_symbol(
        session=db_session,
        market_summary=market_summary,
        risk_context=RiskContext(equity=10_000, allowed_symbols=["BTCUSDT"]),
        market_snapshot=stale_snapshot,
    )

    assert result.risk_accepted is False
    assert result.decision_id == "supervisor_blocked"
    assert result.reasons == ["market_data_stale"]
    assert db_session.query(DecisionRecord).count() == 0
    assert db_session.query(PaperPosition).count() == 0
    assert sink.notifications == []


async def test_decision_lifecycle_blocks_emergency_stop(test_settings, db_session) -> None:
    now = datetime.now(timezone.utc)
    candles = [
        Candle(timestamp=now - timedelta(minutes=15), open=100, high=101, low=99, close=100, volume=10),
        Candle(timestamp=now, open=100, high=103, low=99.5, close=102, volume=12),
    ]
    market_summary = FeatureEngineService().build_market_summary(
        "BTCUSDT",
        {"15m": candles, "1h": candles, "5m": candles},
    )
    provider = MockLLMProvider(
        {
            "trade_decision": {
                "symbol": "BTCUSDT",
                "regime": "trend_up",
                "strategy": "trend_breakout",
                "action": "enter_long",
                "confidence": 0.8,
                "entry_zone": [101.5, 102.0],
                "stop_loss": 100.0,
                "take_profit": 106.0,
                "requested_leverage": 2,
                "reason_summary": "Breakout continuation.",
            }
        }
    )
    sink = RecordingSink()
    supervisor = SupervisorService()
    supervisor.emergency_stop(db_session)
    lifecycle = DecisionLifecycleService(
        decision_engine=DecisionEngineService(test_settings, provider),
        risk_guard=RiskGuardService(test_settings.runtime.risk, test_settings.runtime.trading.symbols),
        paper_executor=PaperExecutorService(test_settings.runtime.risk),
        supervisor=supervisor,
        notifier=TelegramNotifierService(sink=sink),
    )

    result = await lifecycle.evaluate_symbol(
        session=db_session,
        market_summary=market_summary,
        risk_context=RiskContext(equity=10_000, allowed_symbols=["BTCUSDT"]),
    )

    assert result.risk_accepted is False
    assert result.decision_id == "supervisor_blocked"
    assert result.reasons == ["manual_emergency_stop"]
    assert db_session.query(DecisionRecord).count() == 0
    assert sink.notifications == []
