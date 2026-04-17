from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.core.config import RuntimeStateConfig
from app.core.constants import RUNTIME_CONTROL_KEY
from app.db.models.runtime import RuntimeControl
from app.schemas.runtime import SupervisorState
from app.services.runtime_state import InMemoryRuntimeStateBackend, RuntimeStateStore
from app.services.supervisor import SupervisorService


class MutableClock:
    def __init__(self, start: datetime) -> None:
        self.current = start

    def __call__(self) -> datetime:
        return self.current

    def advance(self, **kwargs: int) -> None:
        self.current += timedelta(**kwargs)


def test_supervisor_pause_and_resume_round_trip(db_session) -> None:
    clock = MutableClock(datetime(2026, 4, 17, 12, 0, tzinfo=timezone.utc))
    runtime_state = RuntimeStateStore(
        InMemoryRuntimeStateBackend(clock=clock),
        RuntimeStateConfig(),
        clock=clock,
    )
    supervisor = SupervisorService(runtime_state=runtime_state)

    paused = supervisor.pause(db_session)

    assert paused.decisioning_paused is True
    assert paused.emergency_stop is False
    assert supervisor.can_accept_new_signals(db_session) is False
    paused_runtime_state = runtime_state.get_supervisor_state()
    assert paused_runtime_state is not None
    assert paused_runtime_state.state == SupervisorState.PAUSED
    assert paused_runtime_state.decisioning_paused is True
    assert paused_runtime_state.emergency_stop is False
    assert paused_runtime_state.collector_running is True

    clock.advance(seconds=1)
    resumed = supervisor.resume(db_session)

    assert resumed.decisioning_paused is False
    assert resumed.emergency_stop is False
    assert supervisor.can_accept_new_signals(db_session) is True
    resumed_runtime_state = runtime_state.get_supervisor_state()
    assert resumed_runtime_state is not None
    assert resumed_runtime_state.state == SupervisorState.RUNNING
    assert resumed_runtime_state.decisioning_paused is False
    assert resumed_runtime_state.emergency_stop is False


def test_supervisor_emergency_stop_reads_and_writes_runtime_state(db_session) -> None:
    clock = MutableClock(datetime(2026, 4, 17, 12, 0, tzinfo=timezone.utc))
    runtime_state = RuntimeStateStore(
        InMemoryRuntimeStateBackend(clock=clock),
        RuntimeStateConfig(),
        clock=clock,
    )
    existing_state = RuntimeControl(
        control_key=RUNTIME_CONTROL_KEY,
        decisioning_paused=True,
        emergency_stop=True,
    )
    db_session.add(existing_state)
    db_session.commit()

    supervisor = SupervisorService(runtime_state=runtime_state)
    synced_state = supervisor.get_state(db_session)

    assert synced_state.decisioning_paused is True
    assert synced_state.emergency_stop is True
    seeded_runtime_state = runtime_state.get_supervisor_state()
    assert seeded_runtime_state is not None
    assert seeded_runtime_state.state == SupervisorState.EMERGENCY_STOP
    assert seeded_runtime_state.decisioning_paused is True
    assert seeded_runtime_state.emergency_stop is True

    clock.advance(seconds=1)
    stopped_state = supervisor.emergency_stop(db_session)

    assert stopped_state.decisioning_paused is True
    assert stopped_state.emergency_stop is True
    assert supervisor.can_accept_new_signals(db_session) is False
    runtime_after_stop = runtime_state.get_supervisor_state()
    assert runtime_after_stop is not None
    assert runtime_after_stop.state == SupervisorState.EMERGENCY_STOP
    assert runtime_after_stop.pause_reason == "emergency_stop"
    assert runtime_after_stop.emergency_stop_reason == "manual_emergency_stop"
    assert runtime_after_stop.collector_running is True

    resumed_state = supervisor.resume(db_session)
    assert resumed_state.decisioning_paused is True
    assert resumed_state.emergency_stop is True


def test_supervisor_degraded_state_pauses_decisions_without_persisting_manual_pause(db_session) -> None:
    clock = MutableClock(datetime(2026, 4, 17, 12, 0, tzinfo=timezone.utc))
    runtime_state = RuntimeStateStore(
        InMemoryRuntimeStateBackend(clock=clock),
        RuntimeStateConfig(),
        clock=clock,
    )
    supervisor = SupervisorService(runtime_state=runtime_state, clock=clock)

    manual_state = supervisor.get_state(db_session)
    degraded_runtime_state = supervisor.apply_operational_state(
        db_session,
        degraded_reasons=["market_data_stale", "market_snapshots_incomplete"],
        operational_pause_reasons=["market_data_stale"],
        market_data_stale=True,
        collector_running=True,
    )

    assert degraded_runtime_state.state == SupervisorState.DEGRADED
    assert degraded_runtime_state.decisioning_paused is True
    assert degraded_runtime_state.market_data_stale is True
    assert degraded_runtime_state.collector_running is True
    assert manual_state.decisioning_paused is False
    assert supervisor.can_accept_new_signals(db_session) is False

    clock.advance(seconds=1)
    recovered_runtime_state = supervisor.apply_operational_state(
        db_session,
        degraded_reasons=[],
        operational_pause_reasons=[],
        market_data_stale=False,
        collector_running=True,
    )

    assert recovered_runtime_state.state == SupervisorState.RUNNING
    assert recovered_runtime_state.decisioning_paused is False
    assert recovered_runtime_state.market_data_stale is False


def test_runtime_state_locks_are_exclusive_until_release_or_expiry() -> None:
    clock = MutableClock(datetime(2026, 4, 17, 12, 0, tzinfo=timezone.utc))
    runtime_state = RuntimeStateStore(
        InMemoryRuntimeStateBackend(clock=clock),
        RuntimeStateConfig(decision_lock_ttl_seconds=5),
        clock=clock,
    )

    first_lock = runtime_state.acquire_lock("decision:BTCUSDT")
    assert first_lock is not None
    assert runtime_state.acquire_lock("decision:BTCUSDT") is None

    assert runtime_state.release_lock(first_lock) is True
    second_lock = runtime_state.acquire_lock("decision:BTCUSDT")
    assert second_lock is not None

    expiring_lock = runtime_state.acquire_lock("decision:ETHUSDT")
    assert expiring_lock is not None
    clock.advance(seconds=6)

    assert runtime_state.acquire_lock("decision:ETHUSDT") is not None
