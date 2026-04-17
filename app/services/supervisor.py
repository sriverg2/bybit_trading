"""Supervisor runtime controls."""

from __future__ import annotations

import logging

from sqlalchemy.orm import Session

from app.core.config import SupervisorConfig
from app.core.constants import RUNTIME_CONTROL_KEY
from app.db.models.runtime import RuntimeControl
from app.schemas.health import HealthStatus, ServiceHealth
from app.schemas.runtime import RuntimeLock, SupervisorRuntimeState
from app.services.runtime_state import InMemoryRuntimeStateBackend, RuntimeStateError, RuntimeStateStore

LOGGER = logging.getLogger(__name__)


class SupervisorService:
    """Pause, resume, and emergency-stop decisioning."""

    def __init__(
        self,
        runtime_state: RuntimeStateStore | None = None,
        config: SupervisorConfig | None = None,
    ) -> None:
        self._runtime_state = runtime_state or RuntimeStateStore(InMemoryRuntimeStateBackend())
        self._config = config or SupervisorConfig()

    @property
    def runtime_state(self) -> RuntimeStateStore:
        """Expose the runtime-state store for coordinated integrations."""

        return self._runtime_state

    def get_state(self, session: Session) -> RuntimeControl:
        """Fetch the synchronized runtime control row."""

        state = self.initialize(session)
        return state

    def initialize(self, session: Session) -> RuntimeControl:
        """Seed Redis from the DB row or mirror Redis state back into the row."""

        state = self._ensure_db_state(session)
        runtime_state = self._runtime_state.get_supervisor_state()
        if runtime_state is None:
            runtime_state = self._runtime_state_from_row(state)
            self._runtime_state.set_supervisor_state(
                decisioning_paused=runtime_state.decisioning_paused,
                emergency_stop=runtime_state.emergency_stop,
                notifications_paused=runtime_state.notifications_paused,
                pause_reason=runtime_state.pause_reason,
                emergency_stop_reason=runtime_state.emergency_stop_reason,
                updated_at=runtime_state.updated_at,
            )
        else:
            self._sync_row_from_runtime(state, runtime_state, session)
        self._publish_service_state(runtime_state)
        return state

    def pause(self, session: Session) -> RuntimeControl:
        """Pause decisioning."""

        state = self.initialize(session)
        runtime_state = self._runtime_state.get_supervisor_state() or self._runtime_state_from_row(state)
        runtime_state = self._runtime_state.set_supervisor_state(
            decisioning_paused=True,
            emergency_stop=runtime_state.emergency_stop,
            notifications_paused=runtime_state.notifications_paused,
            pause_reason="manual_pause",
            emergency_stop_reason=runtime_state.emergency_stop_reason,
        )
        self._sync_row_from_runtime(state, runtime_state, session)
        self._publish_service_state(runtime_state)
        return state

    def resume(self, session: Session) -> RuntimeControl:
        """Resume decisioning if no emergency stop is active."""

        state = self.initialize(session)
        runtime_state = self._runtime_state.get_supervisor_state() or self._runtime_state_from_row(state)
        if not runtime_state.emergency_stop:
            runtime_state = self._runtime_state.set_supervisor_state(
                decisioning_paused=False,
                emergency_stop=False,
                notifications_paused=runtime_state.notifications_paused,
                pause_reason=None,
                emergency_stop_reason=None,
            )
            self._sync_row_from_runtime(state, runtime_state, session)
            self._publish_service_state(runtime_state)
        return state

    def emergency_stop(self, session: Session) -> RuntimeControl:
        """Reject future signals until manually cleared."""

        state = self.initialize(session)
        runtime_state = self._runtime_state.get_supervisor_state() or self._runtime_state_from_row(state)
        runtime_state = self._runtime_state.set_supervisor_state(
            decisioning_paused=True,
            emergency_stop=True,
            notifications_paused=runtime_state.notifications_paused,
            pause_reason="emergency_stop",
            emergency_stop_reason="manual_emergency_stop",
        )
        self._sync_row_from_runtime(state, runtime_state, session)
        self._publish_service_state(runtime_state)
        return state

    def can_accept_new_signals(self, session: Session) -> bool:
        """Return whether runtime state allows new trading decisions."""

        try:
            state = self.get_state(session)
        except RuntimeStateError as exc:
            LOGGER.warning("Supervisor cannot read runtime state; rejecting new signals: %s", exc)
            return False
        if state.emergency_stop:
            return False
        if self._config.reject_signals_when_paused and state.decisioning_paused:
            return False
        return True

    def try_acquire_symbol_decision_lock(self, symbol: str) -> RuntimeLock | None:
        """Attempt to acquire a per-symbol decision lock."""

        try:
            return self._runtime_state.acquire_lock(f"decision:{symbol.upper()}")
        except RuntimeStateError as exc:
            LOGGER.warning("Supervisor cannot acquire decision lock for %s: %s", symbol, exc)
            return None

    def release_symbol_decision_lock(self, lock: RuntimeLock) -> bool:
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
            details["decisioning_paused"] = runtime_state.decisioning_paused
            details["emergency_stop"] = runtime_state.emergency_stop
            details["notifications_paused"] = runtime_state.notifications_paused
        return ServiceHealth(
            name="supervisor",
            status=HealthStatus.OK if backend_available else HealthStatus.DOWN,
            details=details,
        )

    def _ensure_db_state(self, session: Session) -> RuntimeControl:
        state = session.query(RuntimeControl).filter(RuntimeControl.control_key == RUNTIME_CONTROL_KEY).one_or_none()
        if state is None:
            state = RuntimeControl(control_key=RUNTIME_CONTROL_KEY)
            session.add(state)
            session.commit()
            session.refresh(state)
        return state

    def _runtime_state_from_row(self, state: RuntimeControl) -> SupervisorRuntimeState:
        return SupervisorRuntimeState(
            decisioning_paused=state.decisioning_paused,
            emergency_stop=state.emergency_stop,
            notifications_paused=state.notifications_paused,
            updated_at=state.updated_at,
        )

    def _sync_row_from_runtime(
        self,
        state: RuntimeControl,
        runtime_state: SupervisorRuntimeState,
        session: Session,
    ) -> None:
        state.decisioning_paused = runtime_state.decisioning_paused
        state.emergency_stop = runtime_state.emergency_stop
        state.notifications_paused = runtime_state.notifications_paused
        session.commit()
        session.refresh(state)

    def _publish_service_state(self, runtime_state: SupervisorRuntimeState) -> None:
        try:
            self._runtime_state.set_service_state(
                "supervisor",
                status="running",
                details={
                    "decisioning_paused": runtime_state.decisioning_paused,
                    "emergency_stop": runtime_state.emergency_stop,
                    "notifications_paused": runtime_state.notifications_paused,
                },
            )
        except RuntimeStateError as exc:
            LOGGER.warning("Supervisor could not update service state: %s", exc)
