"""Health and readiness response schemas."""

from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel, Field


class HealthStatus(StrEnum):
    OK = "ok"
    DEGRADED = "degraded"
    DOWN = "down"


class ServiceHealth(BaseModel):
    """Health snapshot for an individual service."""

    name: str
    status: HealthStatus
    details: dict[str, str | int | float | bool] = Field(default_factory=dict)

