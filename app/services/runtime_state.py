"""Redis-backed runtime state helpers for ephemeral coordination."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from threading import RLock
from typing import Protocol
from uuid import uuid4

from redis import Redis

from app.core.config import RuntimeStateConfig
from app.schemas.runtime import (
    TaskRuntimeMarker,
    RuntimeScalar,
    FreshnessMarker,
    RuntimeLock,
    ServiceRuntimeState,
    SupervisorRuntimeState,
    SymbolRuntimeMarker,
)

LOGGER = logging.getLogger(__name__)


def utc_now() -> datetime:
    """Return the current UTC timestamp."""

    return datetime.now(timezone.utc)


class RuntimeStateError(RuntimeError):
    """Raised when the runtime-state backend cannot complete an operation."""


class RuntimeStateBackend(Protocol):
    """Minimal backend contract used by the runtime-state service."""

    backend_name: str

    def get(self, key: str) -> str | None:
        """Return the stored value for a key, if present."""

    def set(self, key: str, value: str, ttl_seconds: int | None = None) -> None:
        """Store a value, optionally with a TTL."""

    def delete(self, key: str) -> int:
        """Delete a key and return the number of removed rows."""

    def set_if_absent(self, key: str, value: str, ttl_seconds: int) -> bool:
        """Set a value only if the key does not already exist."""

    def compare_and_delete(self, key: str, expected_value: str) -> bool:
        """Delete a key only when it still contains the expected value."""

    def ping(self) -> bool:
        """Check whether the backend is reachable."""

    def close(self) -> None:
        """Release any backend resources."""


class RedisRuntimeStateBackend:
    """Redis implementation of the runtime-state backend."""

    backend_name = "redis"

    def __init__(self, client: Redis) -> None:
        self._client = client

    def get(self, key: str) -> str | None:
        return self._client.get(key)

    def set(self, key: str, value: str, ttl_seconds: int | None = None) -> None:
        self._client.set(name=key, value=value, ex=ttl_seconds)

    def delete(self, key: str) -> int:
        return int(self._client.delete(key))

    def set_if_absent(self, key: str, value: str, ttl_seconds: int) -> bool:
        return bool(self._client.set(name=key, value=value, nx=True, ex=ttl_seconds))

    def compare_and_delete(self, key: str, expected_value: str) -> bool:
        deleted = self._client.eval(
            """
            if redis.call("get", KEYS[1]) == ARGV[1] then
                return redis.call("del", KEYS[1])
            end
            return 0
            """,
            1,
            key,
            expected_value,
        )
        return bool(deleted)

    def ping(self) -> bool:
        return bool(self._client.ping())

    def close(self) -> None:
        self._client.close()


class InMemoryRuntimeStateBackend:
    """Small in-memory backend used by tests and isolated service instances."""

    backend_name = "memory"

    def __init__(self, *, clock=utc_now) -> None:
        self._clock = clock
        self._lock = RLock()
        self._values: dict[str, str] = {}
        self._expires_at: dict[str, datetime | None] = {}

    def get(self, key: str) -> str | None:
        with self._lock:
            self._purge_expired(key)
            return self._values.get(key)

    def set(self, key: str, value: str, ttl_seconds: int | None = None) -> None:
        with self._lock:
            self._values[key] = value
            self._expires_at[key] = self._expiry(ttl_seconds)

    def delete(self, key: str) -> int:
        with self._lock:
            self._purge_expired(key)
            existed = key in self._values
            self._values.pop(key, None)
            self._expires_at.pop(key, None)
            return int(existed)

    def set_if_absent(self, key: str, value: str, ttl_seconds: int) -> bool:
        with self._lock:
            self._purge_expired(key)
            if key in self._values:
                return False
            self._values[key] = value
            self._expires_at[key] = self._expiry(ttl_seconds)
            return True

    def compare_and_delete(self, key: str, expected_value: str) -> bool:
        with self._lock:
            self._purge_expired(key)
            if self._values.get(key) != expected_value:
                return False
            self._values.pop(key, None)
            self._expires_at.pop(key, None)
            return True

    def ping(self) -> bool:
        return True

    def close(self) -> None:
        return None

    def _expiry(self, ttl_seconds: int | None) -> datetime | None:
        if ttl_seconds is None:
            return None
        return self._clock() + timedelta(seconds=ttl_seconds)

    def _purge_expired(self, key: str) -> None:
        expires_at = self._expires_at.get(key)
        if expires_at is not None and expires_at <= self._clock():
            self._values.pop(key, None)
            self._expires_at.pop(key, None)


class RuntimeStateStore:
    """Typed runtime-state abstraction that hides raw backend commands."""

    def __init__(
        self,
        backend: RuntimeStateBackend,
        config: RuntimeStateConfig | None = None,
        *,
        clock=utc_now,
    ) -> None:
        self._backend = backend
        self._config = config or RuntimeStateConfig()
        self._clock = clock
        self._prefix = self._config.key_prefix.rstrip(":")

    @property
    def backend_name(self) -> str:
        """Return the backend identifier used for the store."""

        return self._backend.backend_name

    @property
    def freshness_ttl_seconds(self) -> int:
        """Return the default TTL for freshness markers."""

        return self._config.freshness_marker_ttl_seconds

    @property
    def symbol_marker_ttl_seconds(self) -> int:
        """Return the default TTL for symbol-scoped markers."""

        return self._config.symbol_marker_ttl_seconds

    @property
    def decision_lock_ttl_seconds(self) -> int:
        """Return the default TTL for decision locks."""

        return self._config.decision_lock_ttl_seconds

    @property
    def task_marker_ttl_seconds(self) -> int:
        """Return the default TTL for task/cadence markers."""

        return self._config.task_marker_ttl_seconds

    def ping(self) -> bool:
        """Check whether the runtime-state backend is reachable."""

        return self._run("ping", self._backend.ping)

    def close(self) -> None:
        """Close the underlying backend."""

        try:
            self._backend.close()
        except Exception as exc:  # pragma: no cover - defensive shutdown logging
            LOGGER.warning("Runtime state backend close failed: %s", exc)

    def get_supervisor_state(self) -> SupervisorRuntimeState | None:
        """Return the current supervisor runtime state."""

        payload = self._run("get supervisor state", lambda: self._backend.get(self._key("control", "supervisor")))
        if payload is None:
            return None
        return SupervisorRuntimeState.model_validate_json(payload)

    def set_supervisor_state(self, runtime_state: SupervisorRuntimeState) -> SupervisorRuntimeState:
        """Persist the current supervisor runtime state."""

        self._run(
            "set supervisor state",
            lambda: self._backend.set(self._key("control", "supervisor"), runtime_state.model_dump_json()),
        )
        return runtime_state

    def get_service_state(self, service_name: str) -> ServiceRuntimeState | None:
        """Return the last known lightweight state for a service."""

        payload = self._run(
            "get service state",
            lambda: self._backend.get(self._key("service", service_name.lower())),
        )
        if payload is None:
            return None
        return ServiceRuntimeState.model_validate_json(payload)

    def set_service_state(
        self,
        service_name: str,
        *,
        status: str,
        details: dict[str, str | int | float | bool] | None = None,
        updated_at: datetime | None = None,
    ) -> ServiceRuntimeState:
        """Persist a lightweight current state for a service."""

        service_state = ServiceRuntimeState(
            service_name=service_name,
            status=status,
            updated_at=updated_at or self._clock(),
            details=details or {},
        )
        self._run(
            "set service state",
            lambda: self._backend.set(
                self._key("service", service_name.lower()),
                service_state.model_dump_json(),
            ),
        )
        return service_state

    def get_latest_market_snapshot(self) -> FreshnessMarker | None:
        """Return the last global market freshness marker, if present."""

        return self._get_freshness_marker(self._key("freshness", "market", "latest"))

    def mark_latest_market_snapshot(
        self,
        observed_at: datetime,
        *,
        ttl_seconds: int | None = None,
    ) -> FreshnessMarker:
        """Refresh the global market freshness marker."""

        marker = FreshnessMarker(
            marker="market_latest_snapshot",
            observed_at=observed_at,
            expires_at=self._expires_at(ttl_seconds or self.freshness_ttl_seconds),
        )
        self._run(
            "mark latest market snapshot",
            lambda: self._backend.set(
                self._key("freshness", "market", "latest"),
                marker.model_dump_json(),
                ttl_seconds=ttl_seconds or self.freshness_ttl_seconds,
            ),
        )
        return marker

    def get_symbol_market_snapshot(self, symbol: str) -> FreshnessMarker | None:
        """Return the latest per-symbol market freshness marker."""

        return self._get_freshness_marker(self._key("freshness", "market", "symbol", symbol.upper()))

    def mark_symbol_market_snapshot(
        self,
        symbol: str,
        observed_at: datetime,
        *,
        ttl_seconds: int | None = None,
    ) -> FreshnessMarker:
        """Refresh a per-symbol market freshness marker."""

        normalized_symbol = symbol.upper()
        marker = FreshnessMarker(
            marker=f"market_snapshot:{normalized_symbol}",
            observed_at=observed_at,
            expires_at=self._expires_at(ttl_seconds or self.freshness_ttl_seconds),
        )
        self._run(
            "mark symbol market snapshot",
            lambda: self._backend.set(
                self._key("freshness", "market", "symbol", normalized_symbol),
                marker.model_dump_json(),
                ttl_seconds=ttl_seconds or self.freshness_ttl_seconds,
            ),
        )
        return marker

    def get_symbol_marker(self, symbol: str, marker_name: str) -> SymbolRuntimeMarker | None:
        """Return a transient symbol-scoped marker."""

        payload = self._run(
            "get symbol marker",
            lambda: self._backend.get(self._key("symbol", symbol.upper(), "marker", marker_name)),
        )
        if payload is None:
            return None
        return SymbolRuntimeMarker.model_validate_json(payload)

    def set_symbol_marker(
        self,
        symbol: str,
        marker_name: str,
        *,
        value: RuntimeScalar,
        ttl_seconds: int | None = None,
        observed_at: datetime | None = None,
    ) -> SymbolRuntimeMarker:
        """Persist a transient symbol-scoped runtime marker."""

        marker = SymbolRuntimeMarker(
            symbol=symbol.upper(),
            marker=marker_name,
            value=value,
            observed_at=observed_at or self._clock(),
            expires_at=self._expires_at(ttl_seconds or self.symbol_marker_ttl_seconds),
        )
        self._run(
            "set symbol marker",
            lambda: self._backend.set(
                self._key("symbol", symbol.upper(), "marker", marker_name),
                marker.model_dump_json(),
                ttl_seconds=ttl_seconds or self.symbol_marker_ttl_seconds,
            ),
        )
        return marker

    def get_task_marker(self, task_name: str) -> TaskRuntimeMarker | None:
        """Return a transient task marker used by the orchestrator."""

        payload = self._run(
            "get task marker",
            lambda: self._backend.get(self._key("task", task_name)),
        )
        if payload is None:
            return None
        return TaskRuntimeMarker.model_validate_json(payload)

    def set_task_marker(
        self,
        task_name: str,
        *,
        value: RuntimeScalar,
        ttl_seconds: int | None = None,
        observed_at: datetime | None = None,
    ) -> TaskRuntimeMarker:
        """Persist a transient task marker used by the orchestrator."""

        marker = TaskRuntimeMarker(
            task_name=task_name,
            value=value,
            observed_at=observed_at or self._clock(),
            expires_at=self._expires_at(ttl_seconds or self.task_marker_ttl_seconds),
        )
        self._run(
            "set task marker",
            lambda: self._backend.set(
                self._key("task", task_name),
                marker.model_dump_json(),
                ttl_seconds=ttl_seconds or self.task_marker_ttl_seconds,
            ),
        )
        return marker

    def acquire_lock(self, name: str, *, ttl_seconds: int | None = None) -> RuntimeLock | None:
        """Attempt to acquire a lease-style lock."""

        lease_ttl = ttl_seconds or self.decision_lock_ttl_seconds
        key = self._key("lock", name)
        token = str(uuid4())
        acquired_at = self._clock()
        acquired = self._run(
            "acquire lock",
            lambda: self._backend.set_if_absent(key, token, lease_ttl),
        )
        if not acquired:
            return None
        return RuntimeLock(
            name=name,
            key=key,
            token=token,
            acquired_at=acquired_at,
            expires_at=acquired_at + timedelta(seconds=lease_ttl),
        )

    def release_lock(self, lock: RuntimeLock) -> bool:
        """Release a lock if it is still owned by the caller."""

        return self._run(
            "release lock",
            lambda: self._backend.compare_and_delete(lock.key, lock.token),
        )

    def _get_freshness_marker(self, key: str) -> FreshnessMarker | None:
        payload = self._run("get freshness marker", lambda: self._backend.get(key))
        if payload is None:
            return None
        return FreshnessMarker.model_validate_json(payload)

    def _key(self, *parts: str) -> str:
        return ":".join((self._prefix, *parts))

    def _expires_at(self, ttl_seconds: int) -> datetime:
        return self._clock() + timedelta(seconds=ttl_seconds)

    def _run(self, operation: str, func):
        try:
            return func()
        except Exception as exc:
            raise RuntimeStateError(f"runtime state backend failed during {operation}") from exc


def build_runtime_state_store(
    redis_url: str,
    config: RuntimeStateConfig | None = None,
    *,
    clock=utc_now,
) -> RuntimeStateStore:
    """Build a runtime-state store from the configured Redis URL."""

    runtime_state_config = config or RuntimeStateConfig()
    if redis_url.startswith("memory://"):
        return RuntimeStateStore(InMemoryRuntimeStateBackend(clock=clock), runtime_state_config, clock=clock)
    client = Redis.from_url(redis_url, decode_responses=True)
    return RuntimeStateStore(RedisRuntimeStateBackend(client), runtime_state_config, clock=clock)
