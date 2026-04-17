"""Centralized scheduling and orchestration for recurring runtime flows."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from datetime import UTC, date, datetime, timedelta
from hashlib import sha1
from typing import Callable

from sqlalchemy import func

from app.core.config import SchedulingConfig, Settings
from app.db.models.llm import LLMRequestLog
from app.db.models.paper import PaperPosition
from app.schemas.health import HealthStatus, ServiceHealth
from app.schemas.market import MarketFreshnessStatus
from app.schemas.notification import (
    AlertSeverity,
    DailySummaryItem,
    DailySummaryNotification,
    DailySummarySection,
    SystemAlertNotification,
)
from app.schemas.paper import PositionStatus
from app.schemas.risk import RiskContext
from app.schemas.runtime import SupervisorRuntimeState, SupervisorState
from app.services.cost_monitor import (
    BudgetAction,
    BudgetEvaluation,
    CostMonitorService,
    PrimaryModelDecision,
)
from app.services.decision_lifecycle import DecisionLifecycleService
from app.services.feature_engine import FeatureEngineService
from app.services.market_collector import MarketCollectorService
from app.services.runtime_state import RuntimeStateError, RuntimeStateStore
from app.services.supervisor import SupervisorService
from app.services.telegram_notifier import TelegramNotifierService

LOGGER = logging.getLogger(__name__)


def utc_now() -> datetime:
    """Return the current UTC timestamp."""

    return datetime.now(UTC)


def timeframe_to_minutes(timeframe: str) -> int:
    """Convert a timeframe string like 15m or 1h to minutes."""

    normalized = timeframe.strip().lower()
    if normalized.endswith("m"):
        return int(normalized[:-1])
    if normalized.endswith("h"):
        return int(normalized[:-1]) * 60
    raise ValueError(f"unsupported timeframe: {timeframe}")


def floor_timeframe_boundary(now: datetime, timeframe: str) -> datetime:
    """Return the floor-aligned UTC boundary for a timeframe."""

    boundary_seconds = timeframe_to_minutes(timeframe) * 60
    aligned_epoch = int(now.timestamp()) - (int(now.timestamp()) % boundary_seconds)
    return datetime.fromtimestamp(aligned_epoch, tz=UTC)


def decision_slot_key(now: datetime, timeframe: str, grace_seconds: int) -> str | None:
    """Return the active decision slot key when within the boundary grace window."""

    boundary = floor_timeframe_boundary(now, timeframe)
    if (now - boundary).total_seconds() > grace_seconds:
        return None
    return boundary.isoformat()


class RuntimeOrchestratorService:
    """Own the recurring MVP runtime cadences from one centralized service."""

    def __init__(
        self,
        *,
        settings: Settings,
        session_factory: Callable,
        runtime_state: RuntimeStateStore,
        market_collector: MarketCollectorService,
        feature_engine: FeatureEngineService,
        decision_lifecycle: DecisionLifecycleService,
        cost_monitor: CostMonitorService,
        supervisor: SupervisorService,
        notifier: TelegramNotifierService,
        clock=utc_now,
    ) -> None:
        self._settings = settings
        self._config: SchedulingConfig = settings.runtime.scheduling
        self._session_factory = session_factory
        self._runtime_state = runtime_state
        self._market_collector = market_collector
        self._feature_engine = feature_engine
        self._decision_lifecycle = decision_lifecycle
        self._cost_monitor = cost_monitor
        self._supervisor = supervisor
        self._notifier = notifier
        self._clock = clock
        self._task: asyncio.Task[None] | None = None
        self._last_tick_at: datetime | None = None
        self._last_error: str | None = None
        self._last_freshness: MarketFreshnessStatus | None = None
        self._budget_evaluations: dict[str, BudgetEvaluation] = {}
        self._market_snapshot_runs = 0
        self._decision_cycle_runs = 0
        self._cost_monitor_runs = 0
        self._daily_summary_runs = 0

    async def start(self) -> None:
        """Start the background orchestrator task."""

        if not self._config.enabled or not self._settings.runtime.market_collector.enabled:
            self._publish_service_state("disabled")
            return
        if self._task is not None:
            return
        self._publish_service_state("starting")
        self._task = asyncio.create_task(self._run(), name="runtime-orchestrator")

    async def stop(self) -> None:
        """Stop the background orchestrator task."""

        task = self._task
        self._task = None
        if task is None:
            self._publish_service_state("stopped")
            return
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
        self._publish_service_state("stopped")

    async def run_once(self, now: datetime | None = None) -> None:
        """Run one orchestration tick; exposed for tests and startup hooks."""

        if not self._config.enabled or not self._settings.runtime.market_collector.enabled:
            self._publish_service_state("disabled")
            return

        moment = now or self._clock()
        self._last_tick_at = moment
        with self._session_factory() as session:
            previous_state = self._safe_runtime_state(session)
            self._last_freshness = self._market_collector.freshness(moment)
            current_state = self._apply_supervisor_operational_state(session)
            await self._emit_supervisor_alert(previous_state, current_state)

            await self._maybe_run_market_snapshot_cycle(moment)
            await self._maybe_run_cost_monitor_cycle(session, moment)

            previous_state = current_state
            current_state = self._apply_supervisor_operational_state(session)
            await self._emit_supervisor_alert(previous_state, current_state)

            await self._maybe_run_daily_summary_cycle(session, moment)
            await self._maybe_run_decision_cycle(session, moment)

        self._last_error = None
        self._publish_service_state("running")

    def health(self) -> ServiceHealth:
        """Return orchestrator health and cadence state."""

        if not self._config.enabled or not self._settings.runtime.market_collector.enabled:
            return ServiceHealth(
                name="orchestrator",
                status=HealthStatus.OK,
                details={"enabled": False},
            )

        details: dict[str, str | int | float | bool] = {
            "enabled": True,
            "loop_interval_seconds": self._config.loop_interval_seconds,
            "market_snapshot_runs": self._market_snapshot_runs,
            "decision_cycle_runs": self._decision_cycle_runs,
            "cost_monitor_runs": self._cost_monitor_runs,
            "daily_summary_runs": self._daily_summary_runs,
            "last_tick_at": self._last_tick_at.isoformat() if self._last_tick_at is not None else "",
            "last_error": self._last_error or "",
        }
        if self._last_freshness is not None:
            details["global_stale"] = self._last_freshness.global_stale
            details["fresh_symbols"] = self._last_freshness.fresh_symbols
            details["stale_symbols"] = self._last_freshness.stale_symbols
            details["ready_symbols"] = self._last_freshness.ready_symbols

        status = HealthStatus.OK if self._task is not None and self._last_error is None else HealthStatus.DEGRADED
        return ServiceHealth(name="orchestrator", status=status, details=details)

    async def _run(self) -> None:
        while True:
            try:
                await self.run_once()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # pragma: no cover - exercised by runtime integration
                self._last_error = str(exc)
                LOGGER.exception("Runtime orchestrator tick failed: %s", exc)
                self._publish_service_state("degraded")
            await asyncio.sleep(self._config.loop_interval_seconds)

    async def _maybe_run_market_snapshot_cycle(self, now: datetime) -> None:
        task_name = "schedule:market_snapshot"
        marker = self._runtime_state.get_task_marker(task_name)
        if marker is not None and (now - marker.observed_at).total_seconds() < self._config.market_snapshot_interval_seconds:
            return
        await self._run_task_once(
            task_name=task_name,
            slot_key=str(int(now.timestamp()) // self._config.market_snapshot_interval_seconds),
            observed_at=now,
            action=self._run_market_snapshot_cycle,
        )

    async def _maybe_run_cost_monitor_cycle(self, session, now: datetime) -> None:
        task_name = "schedule:cost_monitor"
        marker = self._runtime_state.get_task_marker(task_name)
        if marker is not None and (now - marker.observed_at).total_seconds() < self._config.cost_monitor_interval_seconds:
            return
        await self._run_task_once(
            task_name=task_name,
            slot_key=str(int(now.timestamp()) // self._config.cost_monitor_interval_seconds),
            observed_at=now,
            action=lambda: self._run_cost_monitor_cycle(session, now),
        )

    async def _maybe_run_daily_summary_cycle(self, session, now: datetime) -> None:
        if not self._config.daily_summary_enabled or not self._settings.runtime.notifications.send_daily_summaries:
            return

        summary_time = self._config.daily_summary_time
        if (now.hour, now.minute) < (summary_time.hour, summary_time.minute):
            return

        slot_key = now.date().isoformat()
        marker = self._runtime_state.get_task_marker("schedule:daily_summary")
        if marker is not None and str(marker.value) == slot_key:
            return
        await self._run_task_once(
            task_name="schedule:daily_summary",
            slot_key=slot_key,
            observed_at=now,
            action=lambda: self._run_daily_summary_cycle(session, now.date()),
        )

    async def _maybe_run_decision_cycle(self, session, now: datetime) -> None:
        slot_key = decision_slot_key(
            now,
            self._settings.runtime.trading.timeframes.decision,
            self._config.decision_boundary_grace_seconds,
        )
        if slot_key is None:
            return

        marker = self._runtime_state.get_task_marker("schedule:decision_cycle")
        if marker is not None and str(marker.value) == slot_key:
            return

        await self._run_task_once(
            task_name="schedule:decision_cycle",
            slot_key=slot_key,
            observed_at=now,
            action=lambda: self._run_decision_cycle(session, now),
        )

    async def _run_task_once(self, *, task_name: str, slot_key: str, observed_at: datetime, action) -> None:
        lock = self._runtime_state.acquire_lock(f"{task_name}:{slot_key}", ttl_seconds=30)
        if lock is None:
            return
        try:
            current_marker = self._runtime_state.get_task_marker(task_name)
            if current_marker is not None and str(current_marker.value) == slot_key:
                return
            await action()
            self._runtime_state.set_task_marker(task_name, value=slot_key, observed_at=observed_at)
        finally:
            self._runtime_state.release_lock(lock)

    async def _run_market_snapshot_cycle(self) -> None:
        self._last_freshness = self._market_collector.freshness(self._clock())
        self._market_snapshot_runs += 1

    async def _run_cost_monitor_cycle(self, session, now: datetime) -> None:
        self._cost_monitor.sync_aggregate_windows(session, now)
        credits_snapshot = await self._cost_monitor.poll_openrouter_credits(session)
        evaluations: dict[str, BudgetEvaluation] = {}
        providers = set(self._settings.runtime.cost.provider_budgets)
        if self._settings.runtime.cost.openrouter_credits_polling_enabled:
            providers.add("openrouter")

        session.commit()

        for provider in sorted(providers):
            spend_snapshot = self._cost_monitor.provider_spend_snapshot(
                session,
                provider=provider,
                observed_at=now,
            )
            if provider == "openrouter" and credits_snapshot is not None and credits_snapshot.success:
                spend_snapshot.remaining_credits_usd = credits_snapshot.remaining_credits_usd
            evaluation = self._cost_monitor.evaluate_provider_spend(
                provider=provider,
                projected_daily_spend_usd=spend_snapshot.daily_spend_usd,
                projected_monthly_spend_usd=spend_snapshot.monthly_spend_usd,
                remaining_credits_usd=spend_snapshot.remaining_credits_usd,
            )
            evaluations[provider] = evaluation
            if evaluation.action in {BudgetAction.WARN, BudgetAction.DEGRADE, BudgetAction.SUSPEND}:
                credits_fragment = ""
                if spend_snapshot.remaining_credits_usd is not None:
                    credits_fragment = f" credits_remaining={spend_snapshot.remaining_credits_usd:.4f}"
                await self._notifier.send_budget_alert(
                    (
                        f"{provider} budget state={evaluation.action.value} "
                        f"daily={spend_snapshot.daily_spend_usd:.4f} monthly={spend_snapshot.monthly_spend_usd:.4f}"
                        f"{credits_fragment} "
                        f"reasons={', '.join(evaluation.reasons) or 'none'}"
                    ),
                    delivery_key=f"budget-monitor:{provider}:{evaluation.action.value}:{now.date().isoformat()}",
                )
        self._budget_evaluations = evaluations
        self._cost_monitor_runs += 1

    async def _run_daily_summary_cycle(self, session, summary_date: date) -> None:
        day_start = datetime.combine(summary_date, self._config.daily_summary_time, tzinfo=UTC).replace(
            hour=0,
            minute=0,
            second=0,
            microsecond=0,
        )
        next_day = day_start + timedelta(days=1)
        logs = (
            session.query(LLMRequestLog)
            .filter(LLMRequestLog.created_at >= day_start, LLMRequestLog.created_at < next_day)
            .all()
        )
        cost_summary = self._cost_monitor.summarize_logs(logs)
        open_positions = session.query(PaperPosition).filter(PaperPosition.status == PositionStatus.OPEN.value).count()
        closed_positions = (
            session.query(PaperPosition)
            .filter(
                PaperPosition.status == PositionStatus.CLOSED.value,
                PaperPosition.closed_at >= day_start,
                PaperPosition.closed_at < next_day,
            )
            .count()
        )
        realized_pnl_today = (
            session.query(func.coalesce(func.sum(PaperPosition.realized_pnl), 0.0))
            .filter(
                PaperPosition.status == PositionStatus.CLOSED.value,
                PaperPosition.closed_at >= day_start,
                PaperPosition.closed_at < next_day,
            )
            .scalar()
        )
        sections = [
            DailySummarySection(
                title="Trading",
                items=[
                    DailySummaryItem(label="Open positions", value=str(open_positions)),
                    DailySummaryItem(label="Closed positions today", value=str(closed_positions)),
                    DailySummaryItem(label="Realized PnL today", value=f"{float(realized_pnl_today or 0.0):.4f}"),
                ],
            )
        ]
        if cost_summary.providers:
            provider_items = [
                DailySummaryItem(
                    label=provider_model,
                    value=f"requests={summary.requests} cost={summary.total_cost_usd:.4f}",
                )
                for provider_model, summary in sorted(cost_summary.providers.items())
            ]
            sections.append(DailySummarySection(title="LLM Cost", items=provider_items))

        await self._notifier.send_daily_summary(
            DailySummaryNotification(
                summary_date=summary_date,
                headline=f"DAILY SUMMARY - {summary_date.isoformat()}",
                sections=sections,
                delivery_key=f"daily-summary:{summary_date.isoformat()}",
            )
        )
        self._daily_summary_runs += 1

    async def _run_decision_cycle(self, session, now: datetime) -> None:
        if self._last_freshness is None:
            self._last_freshness = self._market_collector.freshness(now)

        self._apply_supervisor_operational_state(session)
        evaluated_symbols = 0
        for symbol in self._settings.runtime.trading.symbols:
            snapshot = self._market_collector.get_snapshot(symbol, now)
            if snapshot is None:
                continue
            evaluated_symbols += 1
            if snapshot.is_stale or not snapshot.is_ready:
                continue
            market_summary = self._feature_engine.build_market_summary(symbol, snapshot.candles_by_timeframe())
            risk_context = self._build_risk_context(session, symbol)
            await self._decision_lifecycle.evaluate_symbol(
                session=session,
                market_summary=market_summary,
                risk_context=risk_context,
                market_snapshot=snapshot,
            )
        LOGGER.info("Decision cycle completed", extra={"evaluated_symbols": evaluated_symbols, "at": now.isoformat()})
        self._decision_cycle_runs += 1

    def _apply_supervisor_operational_state(self, session) -> SupervisorRuntimeState:
        freshness = self._last_freshness or self._market_collector.freshness(self._clock())
        market_health = self._market_collector.health(self._clock())
        degraded_reasons: list[str] = []
        operational_pause_reasons: list[str] = []

        if market_health.status != HealthStatus.OK:
            degraded_reasons.append("collector_unhealthy")
        if freshness.global_stale:
            degraded_reasons.append("market_data_stale")
            operational_pause_reasons.append("market_data_stale")
        if freshness.ready_symbols < freshness.total_symbols:
            degraded_reasons.append("market_snapshots_incomplete")
            operational_pause_reasons.append("market_snapshots_incomplete")

        primary_decision = self._primary_model_decision()
        if primary_decision.action == BudgetAction.DEGRADE:
            degraded_reasons.append(f"budget_degraded:{primary_decision.provider}")
        elif primary_decision.action == BudgetAction.SUSPEND:
            degraded_reasons.append(f"budget_suspended:{primary_decision.provider}")
            operational_pause_reasons.append(f"budget_suspended:{primary_decision.provider}")

        return self._supervisor.apply_operational_state(
            session,
            degraded_reasons=degraded_reasons,
            operational_pause_reasons=operational_pause_reasons,
            market_data_stale=freshness.global_stale,
            collector_running=True,
        )

    async def _emit_supervisor_alert(
        self,
        previous_state: SupervisorRuntimeState | None,
        current_state: SupervisorRuntimeState,
    ) -> None:
        if previous_state is not None and self._state_signature(previous_state) == self._state_signature(current_state):
            return
        if current_state.state == SupervisorState.RUNNING and previous_state is None:
            return

        severity = AlertSeverity.INFO
        title = "Supervisor running"
        body = "Runtime orchestration is running normally."
        if current_state.state == SupervisorState.PAUSED:
            title = "Supervisor paused"
            body = "New decisions are paused while market collection remains available."
        elif current_state.state == SupervisorState.DEGRADED:
            severity = AlertSeverity.WARNING
            title = "Supervisor degraded"
            body = "Runtime orchestration degraded and may pause new decisions until conditions recover."
        elif current_state.state == SupervisorState.EMERGENCY_STOP:
            severity = AlertSeverity.CRITICAL
            title = "Supervisor emergency stop"
            body = "Emergency stop is active. New decisions are blocked until an operator clears it."

        details = current_state.degraded_reasons or current_state.decision_pause_reasons
        fingerprint = sha1("|".join(self._state_signature(current_state)).encode("utf-8")).hexdigest()[:12]
        await self._notifier.send_system_alert(
            SystemAlertNotification(
                title=title,
                body=body,
                severity=severity,
                details=details,
                delivery_key=f"supervisor-state:{current_state.state.value}:{fingerprint}",
            )
        )

    def _safe_runtime_state(self, session) -> SupervisorRuntimeState | None:
        try:
            return self._supervisor.get_runtime_state(session)
        except RuntimeStateError:
            return None

    def _build_risk_context(self, session, symbol: str) -> RiskContext:
        total_realized_pnl = session.query(func.coalesce(func.sum(PaperPosition.realized_pnl), 0.0)).scalar()
        open_positions = session.query(PaperPosition).filter(PaperPosition.status == PositionStatus.OPEN.value).count()
        open_positions_for_symbol = (
            session.query(PaperPosition)
            .filter(PaperPosition.status == PositionStatus.OPEN.value, PaperPosition.symbol == symbol)
            .count()
        )
        day_start = self._clock().replace(hour=0, minute=0, second=0, microsecond=0)
        daily_realized_pnl = (
            session.query(func.coalesce(func.sum(PaperPosition.realized_pnl), 0.0))
            .filter(
                PaperPosition.status == PositionStatus.CLOSED.value,
                PaperPosition.closed_at >= day_start,
            )
            .scalar()
        )
        equity = max(1.0, self._config.paper_starting_equity_usd + float(total_realized_pnl or 0.0))
        return RiskContext(
            equity=equity,
            daily_realized_pnl=float(daily_realized_pnl or 0.0),
            open_positions=open_positions,
            open_positions_for_symbol=open_positions_for_symbol,
            allowed_symbols=list(self._settings.runtime.trading.symbols),
        )

    def _publish_service_state(self, status: str) -> None:
        try:
            self._runtime_state.set_service_state(
                "orchestrator",
                status=status,
                details={
                    "enabled": self._config.enabled and self._settings.runtime.market_collector.enabled,
                    "market_snapshot_runs": self._market_snapshot_runs,
                    "decision_cycle_runs": self._decision_cycle_runs,
                    "cost_monitor_runs": self._cost_monitor_runs,
                    "daily_summary_runs": self._daily_summary_runs,
                },
            )
        except RuntimeStateError as exc:
            LOGGER.warning("Orchestrator could not update service state: %s", exc)

    @staticmethod
    def _state_signature(state: SupervisorRuntimeState) -> tuple[str, ...]:
        return (
            state.state.value,
            *state.degraded_reasons,
            *state.decision_pause_reasons,
        )

    def _primary_model_decision(self) -> PrimaryModelDecision:
        return self._cost_monitor.build_primary_model_decision(
            primary_provider=self._settings.runtime.llm.primary_provider,
            primary_model=self._settings.runtime.llm.primary_model,
            provider_evaluations=self._budget_evaluations,
        )
