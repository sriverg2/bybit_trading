"""Schemas for ephemeral runtime state stored in Redis."""

from __future__ import annotations

from datetime import datetime
from typing import TypeAlias

from pydantic import BaseModel, ConfigDict, Field

RuntimeScalar: TypeAlias = str | int | float | bool


class SupervisorRuntimeState(BaseModel):
    """Runtime control flags used for pause and emergency-stop coordination."""

    model_config = ConfigDict(extra="forbid")

    decisioning_paused: bool = False
    emergency_stop: bool = False
    notifications_paused: bool = False
    pause_reason: str | None = None
    emergency_stop_reason: str | None = None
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


class RuntimeLock(BaseModel):
    """Lease-style runtime lock backed by Redis."""

    model_config = ConfigDict(extra="forbid")

    name: str
    key: str
    token: str
    acquired_at: datetime
    expires_at: datetime
