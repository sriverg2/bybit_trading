"""Schemas for ephemeral runtime state stored in Redis."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import TypeAlias

from pydantic import BaseModel, ConfigDict, Field

RuntimeScalar: TypeAlias = str | int | float | bool


class SupervisorState(StrEnum):
    """High-level supervisor operating states."""

    RUNNING = "running"
    PAUSED = "paused"
    DEGRADED = "degraded"
    EMERGENCY_STOP = "emergency_stop"


class SupervisorRuntimeState(BaseModel):
    """Runtime control flags used for pause and emergency-stop coordination."""

    model_config = ConfigDict(extra="forbid")

    state: SupervisorState = SupervisorState.RUNNING
    decisioning_paused: bool = False
    manual_pause: bool = False
    emergency_stop: bool = False
    notifications_paused: bool = False
    collector_running: bool = True
    pause_reason: str | None = None
    emergency_stop_reason: str | None = None
    degraded_reasons: list[str] = Field(default_factory=list)
    operational_pause_reasons: list[str] = Field(default_factory=list)
    decision_pause_reasons: list[str] = Field(default_factory=list)
    market_data_stale: bool = False
    updated_at: datetime


class ServiceRuntimeState(BaseModel):
    """Current lightweight state for an application service."""

    model_config = ConfigDict(extra="forbid")

    service_name: str
    status: str
    updated_at: datetime
    details: dict[str, RuntimeScalar] = Field(default_factory=dict)


class FreshnessMarker(BaseModel):
    """Ephemeral timestamp marker used for freshness checks."""

    model_config = ConfigDict(extra="forbid")

    marker: str
    observed_at: datetime
    expires_at: datetime | None = None


class SymbolRuntimeMarker(BaseModel):
    """Transient runtime marker scoped to a single symbol."""

    model_config = ConfigDict(extra="forbid")

    symbol: str
    marker: str
    value: RuntimeScalar
    observed_at: datetime
    expires_at: datetime | None = None


class TaskRuntimeMarker(BaseModel):
    """Transient runtime marker for scheduler/orchestrator bookkeeping."""

    model_config = ConfigDict(extra="forbid")

    task_name: str
    value: RuntimeScalar
    observed_at: datetime
    expires_at: datetime | None = None


class RuntimeLock(BaseModel):
    """Lease-style runtime lock backed by Redis."""

    model_config = ConfigDict(extra="forbid")

    name: str
    key: str
    token: str
    acquired_at: datetime
    expires_at: datetime


class DecisionAdmission(BaseModel):
    """Supervisor admission check for new decision attempts."""

    model_config = ConfigDict(extra="forbid")

    allowed: bool
    state: SupervisorState
    reasons: list[str] = Field(default_factory=list)
