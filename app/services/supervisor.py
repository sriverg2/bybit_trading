"""Supervisor runtime controls and operational state coordination."""

from __future__ import annotations

import logging
from datetime import datetime, timezone

from sqlalchemy.orm import Session

from app.core.config import SupervisorConfig
from app.core.constants import RUNTIME_CONTROL_KEY
from app.db.models.runtime import RuntimeControl
from app.schemas.health import HealthStatus, ServiceHealth
from app.schemas.market import SymbolMarketSnapshot
from app.schemas.runtime import DecisionAdmission, SupervisorRuntimeState, SupervisorState
from app.services.runtime_state import InMemoryRuntimeStateBackend, RuntimeStateError, RuntimeStateStore

LOGGER = logging.getLogger(__name__)


def utc_now() -> datetime:
    """Return the current UTC timestamp."""

    return datetime.now(timezone.utc)


class SupervisorService:
    """Pause, resume, and degrade decisioning without stopping safe collectors."""

    def __init__(
        self,
        runtime_state: RuntimeStateStore | None = None,
        config: SupervisorConfig | None = None,
        *,
        clock=utc_now,
    ) -> None:
        self._runtime_state = runtime_state or RuntimeStateStore(InMemoryRuntimeStateBackend(clock=clock))
        self._config = config or SupervisorConfig()
        self._clock = clock

    @property
    def runtime_state(self) -> RuntimeStateStore:
        """Expose the runtime-state store for coordinated integrations."""

        return self._runtime_state

    def get_state(self, session: Session) -> RuntimeControl:
        """Fetch the durable manual-control row."""

        return self.initialize(session)

    def get_runtime_state(self, session: Session) -> SupervisorRuntimeState:
        """Return the effective supervisor runtime state."""

        self.initialize(session)
        runtime_state = self._runtime_state.get_supervisor_state()
        if runtime_state is None:
            raise RuntimeStateError("supervisor runtime state is not initialized")
        return runtime_state

    def initialize(self, session: Session) -> RuntimeControl:
        """Seed runtime state from durable manual controls and preserve live degradation flags."""

        state = self._ensure_db_state(session)
        existing_runtime_state = self._runtime_state.get_supervisor_state()
        runtime_state = self._build_runtime_state(
            state=state,
            existing_runtime_state=existing_runtime_state,
        )
        if existing_runtime_state is None or existing_runtime_state != runtime_state:
            self._runtime_state.set_supervisor_state(runtime_state)
        self._publish_service_state(runtime_state)
        return state

    def pause(self, session: Session) -> RuntimeControl:
        """Pause decisioning without stopping the market collector."""

        state = self._ensure_db_state(session)
        state.decisioning_paused = True
        state.emergency_stop = False
        session.commit()
        session.refresh(state)
        runtime_state = self._build_runtime_state(
            state=state,
            existing_runtime_state=self._runtime_state.get_supervisor_state(),
            pause_reason="manual_pause",
        )
        self._runtime_state.set_supervisor_state(runtime_state)
        self._publish_service_state(runtime_state)
        return state

    def resume(self, session: Session) -> RuntimeControl:
        """Resume manual pauses when no emergency stop is active."""

        state = self._ensure_db_state(session)
        if state.emergency_stop:
            return state

        state.decisioning_paused = False
        session.commit()
        session.refresh(state)
        runtime_state = self._build_runtime_state(
            state=state,
            existing_runtime_state=self._runtime_state.get_supervisor_state(),
            pause_reason=None,
        )
        self._runtime_state.set_supervisor_state(runtime_state)
        self._publish_service_state(runtime_state)
        return state

    def emergency_stop(self, session: Session) -> RuntimeControl:
        """Reject future signals until explicitly cleared by an operator."""

        state = self._ensure_db_state(session)
        state.decisioning_paused = True
        state.emergency_stop = True
        session.commit()
        session.refresh(state)
        runtime_state = self._build_runtime_state(
            state=state,
            existing_runtime_state=self._runtime_state.get_supervisor_state(),
            pause_reason="emergency_stop",
            emergency_stop_reason="manual_emergency_stop",
        )
        self._runtime_state.set_supervisor_state(runtime_state)
        self._publish_service_state(runtime_state)
        return state

    def apply_operational_state(
        self,
        session: Session,
        *,
        degraded_reasons: list[str],
        operational_pause_reasons: list[str] | None = None,
        market_data_stale: bool = False,
        collector_running: bool = True,
    ) -> SupervisorRuntimeState:
        """Apply live operational conditions without mutating durable manual controls."""

        state = self.initialize(session)
        runtime_state = self._build_runtime_state(
            state=state,
            existing_runtime_state=self._runtime_state.get_supervisor_state(),
            degraded_reasons=degraded_reasons,
            operational_pause_reasons=operational_pause_reasons or [],
            market_data_stale=market_data_stale,
            collector_running=collector_running,
        )
        self._runtime_state.set_supervisor_state(runtime_state)
        self._publish_service_state(runtime_state)
        return runtime_state

    def check_signal_admission(
        self,
        session: Session,
        *,
        market_snapshot: SymbolMarketSnapshot | None = None,
    ) -> DecisionAdmission:
        """Return whether a new decision may start under current controls."""

        try:
            runtime_state = self.get_runtime_state(session)
        except RuntimeStateError as exc:
            LOGGER.warning("Supervisor cannot read runtime state; rejecting new signals: %s", exc)
            return DecisionAdmission(
                allowed=False,
                state=SupervisorState.DEGRADED,
                reasons=["runtime_state_unavailable"],
            )

        reasons = list(runtime_state.decision_pause_reasons)
        if market_snapshot is not None:
            if not market_snapshot.is_ready:
                reasons.append("market_snapshot_not_ready")
            if market_snapshot.is_stale:
                reasons.append("market_data_stale")

        normalized_reasons = self._unique(reasons)
        return DecisionAdmission(
            allowed=not normalized_reasons,
            state=runtime_state.state,
            reasons=normalized_reasons,
        )

    def can_accept_new_signals(
        self,
        session: Session,
        *,
        market_snapshot: SymbolMarketSnapshot | None = None,
    ) -> bool:
        """Return whether runtime state allows new trading decisions."""

        return self.check_signal_admission(session, market_snapshot=market_snapshot).allowed

    def try_acquire_symbol_decision_lock(self, symbol: str):
        """Attempt to acquire a per-symbol decision lock."""

        try:
            return self._runtime_state.acquire_lock(f"decision:{symbol.upper()}")
        except RuntimeStateError as exc:
            LOGGER.warning("Supervisor cannot acquire decision lock for %s: %s", symbol, exc)
            return None

    def release_symbol_decision_lock(self, lock) -> bool:
        """Release a per-symbol decision lock."""

        try:
            return self._runtime_state.release_lock(lock)
        except RuntimeStateError as exc:
            LOGGER.warning("Supervisor failed to release decision lock %s: %s", lock.name, exc)
            return False

    def health(self) -> ServiceHealth:
        """Return supervisor health including runtime-state backend status."""

        details: dict[str, str | int | float | bool] = {
            "backend": self._runtime_state.backend_name,
            "reject_signals_when_paused": self._config.reject_signals_when_paused,
        }
        try:
            backend_available = self._runtime_state.ping()
            runtime_state = self._runtime_state.get_supervisor_state()
        except RuntimeStateError as exc:
            LOGGER.warning("Supervisor health degraded because runtime state is unavailable: %s", exc)
            details["backend_available"] = False
            details["runtime_state_error"] = True
            return ServiceHealth(name="supervisor", status=HealthStatus.DOWN, details=details)

        details["backend_available"] = backend_available
        if runtime_state is not None:
            details["state"] = runtime_state.state.value
            details["decisioning_paused"] = runtime_state.decisioning_paused
            details["manual_pause"] = runtime_state.manual_pause
            details["emergency_stop"] = runtime_state.emergency_stop
            details["notifications_paused"] = runtime_state.notifications_paused
            details["collector_running"] = runtime_state.collector_running
            details["market_data_stale"] = runtime_state.market_data_stale
            details["degraded_reasons"] = ",".join(runtime_state.degraded_reasons)
            details["decision_pause_reasons"] = ",".join(runtime_state.decision_pause_reasons)

        health_status = HealthStatus.OK
        if not backend_available:
            health_status = HealthStatus.DOWN
        elif runtime_state is not None and runtime_state.state in {SupervisorState.DEGRADED, SupervisorState.EMERGENCY_STOP}:
            health_status = HealthStatus.DEGRADED

        return ServiceHealth(name="supervisor", status=health_status, details=details)

    def _ensure_db_state(self, session: Session) -> RuntimeControl:
        state = session.query(RuntimeControl).filter(RuntimeControl.control_key == RUNTIME_CONTROL_KEY).one_or_none()
        if state is None:
            state = RuntimeControl(control_key=RUNTIME_CONTROL_KEY)
            session.add(state)
            session.commit()
            session.refresh(state)
        return state

    def _build_runtime_state(
        self,
        *,
        state: RuntimeControl,
        existing_runtime_state: SupervisorRuntimeState | None,
        degraded_reasons: list[str] | None = None,
        operational_pause_reasons: list[str] | None = None,
        market_data_stale: bool | None = None,
        collector_running: bool | None = None,
        pause_reason: str | None = None,
        emergency_stop_reason: str | None = None,
    ) -> SupervisorRuntimeState:
        manual_pause = bool(state.decisioning_paused and not state.emergency_stop)
        degraded = self._unique(degraded_reasons if degraded_reasons is not None else (
            existing_runtime_state.degraded_reasons if existing_runtime_state is not None else []
        ))
        operational_pause = self._unique(
            operational_pause_reasons
            if operational_pause_reasons is not None
            else (existing_runtime_state.operational_pause_reasons if existing_runtime_state is not None else [])
        )
        notifications_paused = (
            existing_runtime_state.notifications_paused if existing_runtime_state is not None else False
        )
        collector_allowed = collector_running if collector_running is not None else (
            existing_runtime_state.collector_running if existing_runtime_state is not None else True
        )
        active_market_data_stale = market_data_stale if market_data_stale is not None else (
            existing_runtime_state.market_data_stale if existing_runtime_state is not None else False
        )
        active_pause_reason = pause_reason if (manual_pause or state.emergency_stop) else None
        if manual_pause and active_pause_reason is None and existing_runtime_state is not None and existing_runtime_state.manual_pause:
            active_pause_reason = existing_runtime_state.pause_reason
        if manual_pause and active_pause_reason is None:
            active_pause_reason = "manual_pause"
        if state.emergency_stop and active_pause_reason is None and existing_runtime_state is not None:
            active_pause_reason = existing_runtime_state.pause_reason
        if state.emergency_stop and active_pause_reason is None:
            active_pause_reason = "emergency_stop"

        active_emergency_stop_reason = emergency_stop_reason if state.emergency_stop else None
        if state.emergency_stop and active_emergency_stop_reason is None and existing_runtime_state is not None:
            active_emergency_stop_reason = existing_runtime_state.emergency_stop_reason
        if state.emergency_stop and active_emergency_stop_reason is None:
            active_emergency_stop_reason = "manual_emergency_stop"

        decision_pause_reasons: list[str] = []
        if state.emergency_stop:
            decision_pause_reasons.append(active_emergency_stop_reason or "manual_emergency_stop")
        elif manual_pause:
            decision_pause_reasons.append(active_pause_reason or "manual_pause")
        decision_pause_reasons.extend(operational_pause)
        decision_pause_reasons = self._unique(decision_pause_reasons)

        supervisor_state = SupervisorState.RUNNING
        if state.emergency_stop:
            supervisor_state = SupervisorState.EMERGENCY_STOP
        elif manual_pause:
            supervisor_state = SupervisorState.PAUSED
        elif degraded:
            supervisor_state = SupervisorState.DEGRADED

        return SupervisorRuntimeState(
            state=supervisor_state,
            decisioning_paused=bool(decision_pause_reasons),
            manual_pause=manual_pause,
            emergency_stop=state.emergency_stop,
            notifications_paused=notifications_paused,
            collector_running=collector_allowed,
            pause_reason=active_pause_reason,
            emergency_stop_reason=active_emergency_stop_reason,
            degraded_reasons=degraded,
            operational_pause_reasons=operational_pause,
            decision_pause_reasons=decision_pause_reasons,
            market_data_stale=active_market_data_stale,
            updated_at=self._clock(),
        )

    def _publish_service_state(self, runtime_state: SupervisorRuntimeState) -> None:
        try:
            self._runtime_state.set_service_state(
                "supervisor",
                status=runtime_state.state.value,
                details={
                    "decisioning_paused": runtime_state.decisioning_paused,
                    "manual_pause": runtime_state.manual_pause,
                    "emergency_stop": runtime_state.emergency_stop,
                    "collector_running": runtime_state.collector_running,
                    "market_data_stale": runtime_state.market_data_stale,
                    "degraded_reason_count": len(runtime_state.degraded_reasons),
                    "decision_pause_reason_count": len(runtime_state.decision_pause_reasons),
                },
            )
        except RuntimeStateError as exc:
            LOGGER.warning("Supervisor could not update service state: %s", exc)

    @staticmethod
    def _unique(values: list[str]) -> list[str]:
        seen: set[str] = set()
        ordered: list[str] = []
        for value in values:
            if not value or value in seen:
                continue
            seen.add(value)
            ordered.append(value)
        return ordered
