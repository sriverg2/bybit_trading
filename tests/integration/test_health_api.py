from __future__ import annotations

from fastapi.testclient import TestClient

from app.api.main import create_app


def test_health_endpoints_return_expected_shapes(test_settings, db_session) -> None:
    app = create_app(test_settings)
    with TestClient(app) as client:
        live = client.get("/health/live")
        ready = client.get("/health/ready")
        services = client.get("/health/services")

    assert live.status_code == 200
    assert live.json()["status"] == "ok"
    assert ready.status_code == 200
    assert ready.json()["database"] == "ok"
    assert "market_freshness" in ready.json()
    assert "orchestrator" in ready.json()
    assert services.status_code == 200
    assert "market_collector" in services.json()["services"]
    assert "orchestrator" in services.json()["services"]
