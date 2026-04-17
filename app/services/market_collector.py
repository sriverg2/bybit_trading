"""Market collector skeleton with health tracking only."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.schemas.health import HealthStatus, ServiceHealth


class MarketCollectorService:
    """Tracks market-data freshness for health checks."""

    def __init__(self, stale_after_seconds: int = 120) -> None:
        self._stale_after = timedelta(seconds=stale_after_seconds)
        self._last_snapshot_at: datetime | None = None

    def record_snapshot(self, received_at: datetime | None = None) -> None:
        """Mark market data as freshly received."""

        self._last_snapshot_at = received_at or datetime.now(timezone.utc)

    def health(self) -> ServiceHealth:
        """Return current freshness state."""

        if self._last_snapshot_at is None:
            return ServiceHealth(name="market_collector", status=HealthStatus.DEGRADED, details={"state": "no_data"})
        age_seconds = int((datetime.now(timezone.utc) - self._last_snapshot_at).total_seconds())
        status = HealthStatus.OK if age_seconds <= self._stale_after.total_seconds() else HealthStatus.DEGRADED
        return ServiceHealth(name="market_collector", status=status, details={"age_seconds": age_seconds})

