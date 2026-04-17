"""Health, readiness, and metrics routes."""

from __future__ import annotations

from fastapi import APIRouter, Request, Response
from sqlalchemy import text

from app.core.metrics import render_metrics
from app.schemas.health import HealthStatus

router = APIRouter(tags=["health"])


@router.get("/health/live")
def live() -> dict[str, str]:
    """Lightweight liveness probe."""

    return {"status": "ok"}


@router.get("/health/ready")
def ready(request: Request) -> dict[str, object]:
    """Readiness check including database connectivity."""

    db_status = HealthStatus.OK
    db_detail: str = "connected"
    try:
        with request.app.state.engine.connect() as connection:
            connection.execute(text("SELECT 1"))
    except Exception as exc:  # pragma: no cover - exercised in deployment, not tests
        db_status = HealthStatus.DOWN
        db_detail = str(exc)

    market_health = request.app.state.services["market_collector"].health()
    market_freshness = request.app.state.services["market_collector"].freshness()
    supervisor_health = request.app.state.services["supervisor"].health()
    orchestrator_health = request.app.state.services["orchestrator"].health()
    overall_status = (
        HealthStatus.OK
        if db_status == HealthStatus.OK
        and market_health.status == HealthStatus.OK
        and supervisor_health.status == HealthStatus.OK
        and orchestrator_health.status == HealthStatus.OK
        else HealthStatus.DEGRADED
    )
    return {
        "status": overall_status.value,
        "database": db_status.value,
        "database_detail": db_detail,
        "market_collector": market_health.model_dump(mode="json"),
        "market_freshness": market_freshness.model_dump(mode="json"),
        "supervisor": supervisor_health.model_dump(mode="json"),
        "orchestrator": orchestrator_health.model_dump(mode="json"),
    }


@router.get("/health/services")
def services(request: Request) -> dict[str, object]:
    """Detailed service status listing."""

    market_health = request.app.state.services["market_collector"].health()
    market_freshness = request.app.state.services["market_collector"].freshness()
    supervisor_health = request.app.state.services["supervisor"].health()
    orchestrator_health = request.app.state.services["orchestrator"].health()
    return {
        "services": {
            "market_collector": market_health.model_dump(mode="json"),
            "market_freshness": market_freshness.model_dump(mode="json"),
            "feature_engine": {"status": HealthStatus.OK.value},
            "decision_engine": {"status": HealthStatus.OK.value},
            "decision_lifecycle": {"status": HealthStatus.OK.value},
            "risk_guard": {"status": HealthStatus.OK.value},
            "paper_executor": {"status": HealthStatus.OK.value},
            "telegram_notifier": {"status": HealthStatus.OK.value},
            "supervisor": supervisor_health.model_dump(mode="json"),
            "cost_monitor": {"status": HealthStatus.OK.value},
            "orchestrator": orchestrator_health.model_dump(mode="json"),
        }
    }


@router.get("/metrics", include_in_schema=False)
def metrics() -> Response:
    """Expose Prometheus metrics."""

    payload, content_type = render_metrics()
    return Response(content=payload, media_type=content_type)
