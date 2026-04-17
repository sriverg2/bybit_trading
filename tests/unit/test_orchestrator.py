from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app.core.config import MarketCollectorConfig, RuntimeStateConfig
from app.db.models.llm import ProviderCreditSnapshot
from app.db.session import build_session_factory
from app.schemas.cost import ProviderCreditBalance
from app.schemas.market import Candle, MarketTicker
from app.schemas.runtime import SupervisorState
from app.services.cost_monitor import CostMonitorService
from app.services.feature_engine import FeatureEngineService
from app.services.market_collector import MarketCollectorService
from app.services.orchestrator import RuntimeOrchestratorService, decision_slot_key
from app.services.runtime_state import InMemoryRuntimeStateBackend, RuntimeStateStore
from app.services.supervisor import SupervisorService
from app.services.telegram_notifier import TelegramNotifierService
from app.services.bybit_market import MarketDataEvent, MarketEventKind


class MutableClock:
    def __init__(self, start: datetime) -> None:
        self.current = start

    def __call__(self) -> datetime:
        return self.current

    def advance(self, **kwargs: int) -> None:
        self.current += timedelta(**kwargs)


class RecordingSink:
    transport_name = "recording"

    def __init__(self) -> None:
        self.notifications = []

    async def send(self, notification) -> None:
        self.notifications.append(notification)

    async def aclose(self) -> None:
        return None


class RecordingDecisionLifecycle:
    def __init__(self) -> None:
        self.calls: list[str] = []

    async def evaluate_symbol(self, *, session, market_summary, risk_context, market_snapshot=None):
        self.calls.append(market_summary.symbol)
        return None


class StaticCreditsClient:
    def __init__(self, *, total_credits_usd: float, total_usage_usd: float) -> None:
        self._total_credits_usd = total_credits_usd
        self._total_usage_usd = total_usage_usd

    async def fetch_credits(self) -> ProviderCreditBalance:
        return ProviderCreditBalance(
            provider="openrouter",
            total_credits_usd=self._total_credits_usd,
            total_usage_usd=self._total_usage_usd,
            remaining_credits_usd=max(0.0, self._total_credits_usd - self._total_usage_usd),
            latency_ms=10,
            raw_payload={"data": {"total_credits": self._total_credits_usd, "total_usage": self._total_usage_usd}},
        )


def test_decision_slot_key_honors_15m_boundaries_and_grace() -> None:
    boundary = datetime(2026, 4, 17, 12, 15, 45, tzinfo=timezone.utc)
    late = datetime(2026, 4, 17, 12, 17, 0, tzinfo=timezone.utc)

    assert decision_slot_key(boundary, "15m", grace_seconds=90) == datetime(
        2026, 4, 17, 12, 15, tzinfo=timezone.utc
    ).isoformat()
    assert decision_slot_key(late, "15m", grace_seconds=90) is None


@pytest.mark.asyncio
async def test_orchestrator_marks_stale_boundary_as_degraded_and_skips_decisions(test_settings, db_session) -> None:
    clock = MutableClock(datetime(2026, 4, 17, 12, 15, 5, tzinfo=timezone.utc))
    runtime_state = RuntimeStateStore(
        InMemoryRuntimeStateBackend(clock=clock),
        RuntimeStateConfig(),
        clock=clock,
    )
    settings = test_settings.model_copy(deep=True)
    settings.runtime.market_collector.enabled = True
    settings.runtime.market_collector.bootstrap_history = False
    settings.runtime.market_collector.stale_after_seconds = 30
    settings.runtime.scheduling.loop_interval_seconds = 0.1
    settings.runtime.scheduling.market_snapshot_interval_seconds = 5
    settings.runtime.scheduling.cost_monitor_interval_seconds = 300
    settings.runtime.scheduling.daily_summary_enabled = False
    settings.runtime.scheduling.decision_boundary_grace_seconds = 90

    collector = MarketCollectorService(
        symbols=["BTCUSDT"],
        timeframes=["1h", "15m", "5m"],
        config=MarketCollectorConfig(
            enabled=True,
            bootstrap_history=False,
            stale_after_seconds=30,
        ),
        runtime_state=runtime_state,
    )
    _seed_ready_snapshot(collector, observed_at=clock() - timedelta(minutes=15))
    decision_lifecycle = RecordingDecisionLifecycle()
    sink = RecordingSink()
    supervisor = SupervisorService(runtime_state=runtime_state, clock=clock)
    orchestrator = RuntimeOrchestratorService(
        settings=settings,
        session_factory=build_session_factory(db_session.get_bind()),
        runtime_state=runtime_state,
        market_collector=collector,
        feature_engine=FeatureEngineService(),
        decision_lifecycle=decision_lifecycle,
        cost_monitor=CostMonitorService(settings.runtime.cost),
        supervisor=supervisor,
        notifier=TelegramNotifierService(sink=sink),
        clock=clock,
    )

    await orchestrator.run_once(clock())

    runtime = supervisor.get_runtime_state(db_session)
    assert runtime.state == SupervisorState.DEGRADED
    assert runtime.decisioning_paused is True
    assert runtime.collector_running is True
    assert decision_lifecycle.calls == []
    assert runtime_state.get_task_marker("schedule:decision_cycle") is not None


@pytest.mark.asyncio
async def test_orchestrator_runs_decision_cycle_once_per_boundary(test_settings, db_session) -> None:
    clock = MutableClock(datetime(2026, 4, 17, 12, 15, 5, tzinfo=timezone.utc))
    runtime_state = RuntimeStateStore(
        InMemoryRuntimeStateBackend(clock=clock),
        RuntimeStateConfig(),
        clock=clock,
    )
    settings = test_settings.model_copy(deep=True)
    settings.runtime.market_collector.enabled = True
    settings.runtime.market_collector.bootstrap_history = False
    settings.runtime.market_collector.stale_after_seconds = 120
    settings.runtime.scheduling.loop_interval_seconds = 0.1
    settings.runtime.scheduling.market_snapshot_interval_seconds = 5
    settings.runtime.scheduling.cost_monitor_interval_seconds = 300
    settings.runtime.scheduling.daily_summary_enabled = False
    settings.runtime.scheduling.decision_boundary_grace_seconds = 90

    collector = MarketCollectorService(
        symbols=["BTCUSDT"],
        timeframes=["1h", "15m", "5m"],
        config=MarketCollectorConfig(
            enabled=True,
            bootstrap_history=False,
            stale_after_seconds=120,
        ),
        runtime_state=runtime_state,
    )
    _seed_ready_snapshot(collector, observed_at=clock())
    decision_lifecycle = RecordingDecisionLifecycle()
    orchestrator = RuntimeOrchestratorService(
        settings=settings,
        session_factory=build_session_factory(db_session.get_bind()),
        runtime_state=runtime_state,
        market_collector=collector,
        feature_engine=FeatureEngineService(),
        decision_lifecycle=decision_lifecycle,
        cost_monitor=CostMonitorService(settings.runtime.cost),
        supervisor=SupervisorService(runtime_state=runtime_state, clock=clock),
        notifier=TelegramNotifierService(sink=RecordingSink()),
        clock=clock,
    )

    await orchestrator.run_once(clock())
    clock.advance(seconds=20)
    await orchestrator.run_once(clock())

    assert decision_lifecycle.calls == ["BTCUSDT"]
    assert runtime_state.get_task_marker("schedule:decision_cycle") is not None


@pytest.mark.asyncio
async def test_orchestrator_polls_openrouter_credits_and_alerts_when_low(test_settings, db_session) -> None:
    clock = MutableClock(datetime(2026, 4, 17, 12, 7, 0, tzinfo=timezone.utc))
    runtime_state = RuntimeStateStore(
        InMemoryRuntimeStateBackend(clock=clock),
        RuntimeStateConfig(),
        clock=clock,
    )
    settings = test_settings.model_copy(deep=True)
    settings.runtime.llm.primary_provider = "openrouter"
    settings.runtime.llm.primary_model = "openai/gpt-4.1-mini"
    settings.runtime.market_collector.enabled = True
    settings.runtime.market_collector.bootstrap_history = False
    settings.runtime.market_collector.stale_after_seconds = 120
    settings.runtime.scheduling.loop_interval_seconds = 0.1
    settings.runtime.scheduling.market_snapshot_interval_seconds = 5
    settings.runtime.scheduling.cost_monitor_interval_seconds = 300
    settings.runtime.scheduling.daily_summary_enabled = False
    settings.runtime.cost.openrouter_low_credits_threshold_usd = 2.0

    collector = MarketCollectorService(
        symbols=["BTCUSDT"],
        timeframes=["1h", "15m", "5m"],
        config=MarketCollectorConfig(
            enabled=True,
            bootstrap_history=False,
            stale_after_seconds=120,
        ),
        runtime_state=runtime_state,
    )
    _seed_ready_snapshot(collector, observed_at=clock())
    sink = RecordingSink()
    supervisor = SupervisorService(runtime_state=runtime_state, clock=clock)
    orchestrator = RuntimeOrchestratorService(
        settings=settings,
        session_factory=build_session_factory(db_session.get_bind()),
        runtime_state=runtime_state,
        market_collector=collector,
        feature_engine=FeatureEngineService(),
        decision_lifecycle=RecordingDecisionLifecycle(),
        cost_monitor=CostMonitorService(
            settings.runtime.cost,
            openrouter_credits_client=StaticCreditsClient(total_credits_usd=10.0, total_usage_usd=8.75),
        ),
        supervisor=supervisor,
        notifier=TelegramNotifierService(sink=sink),
        clock=clock,
    )

    await orchestrator.run_once(clock())

    runtime = supervisor.get_runtime_state(db_session)
    snapshot = db_session.query(ProviderCreditSnapshot).one()

    assert snapshot.provider == "openrouter"
    assert snapshot.remaining_credits_usd == 1.25
    assert runtime.state == SupervisorState.DEGRADED
    assert any("openrouter credits below low threshold" in notification.text for notification in sink.notifications)


def _seed_ready_snapshot(service: MarketCollectorService, *, observed_at: datetime) -> None:
    service.ingest_event(
        MarketDataEvent(
            kind=MarketEventKind.TICKER,
            symbol="BTCUSDT",
            received_at=observed_at,
            ticker=MarketTicker(
                symbol="BTCUSDT",
                last_price=65_000.0,
                mark_price=64_995.0,
                index_price=64_990.0,
                bid_price=64_999.0,
                ask_price=65_001.0,
                volume_24h=1_000.0,
                turnover_24h=65_000_000.0,
                timestamp=observed_at,
            ),
        )
    )
    for timeframe, minutes in {"1h": 60, "15m": 15, "5m": 5}.items():
        for offset in (2, 1):
            candle_time = observed_at - timedelta(minutes=minutes * offset)
            service.ingest_event(
                MarketDataEvent(
                    kind=MarketEventKind.KLINE,
                    symbol="BTCUSDT",
                    timeframe=timeframe,
                    received_at=observed_at,
                    candle=Candle(
                        timestamp=candle_time,
                        open=64_900.0 + offset,
                        high=65_050.0 + offset,
                        low=64_850.0 + offset,
                        close=65_000.0 + offset,
                        volume=10.0 + offset,
                    ),
                )
            )
