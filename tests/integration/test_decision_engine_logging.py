from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app.db.models.llm import LLMRequestLog, LLMUsageAggregate
from app.providers.errors import LLMProviderError
from app.providers.mock import MockLLMProvider
from app.schemas.market import Candle
from app.services.cost_monitor import CostMonitorService
from app.services.decision_engine import DecisionEngineService
from app.services.feature_engine import FeatureEngineService


def _market_summary():
    now = datetime.now(timezone.utc)
    candles = [
        Candle(timestamp=now - timedelta(minutes=15), open=100, high=101, low=99, close=100, volume=10),
        Candle(timestamp=now, open=100, high=103, low=99.5, close=102, volume=12),
    ]
    return FeatureEngineService().build_market_summary(
        "BTCUSDT",
        {"15m": candles, "1h": candles, "5m": candles},
    )


@pytest.mark.asyncio
async def test_decision_engine_logs_parse_success_and_budget_hook(test_settings, db_session) -> None:
    provider = MockLLMProvider(
        {
            "trade_decision": {
                "symbol": "BTCUSDT",
                "regime": "trend_up",
                "strategy": "trend_breakout",
                "action": "enter_long",
                "confidence": 0.8,
                "entry_zone": [101.5, 102.0],
                "stop_loss": 100.0,
                "take_profit": 106.0,
                "requested_leverage": 2,
                "reason_summary": "Breakout continuation.",
            }
        }
    )
    service = DecisionEngineService(
        test_settings,
        provider,
        cost_monitor=CostMonitorService(test_settings.runtime.cost),
    )

    await service.request_decision(db_session, _market_summary())

    log = db_session.query(LLMRequestLog).one()
    aggregates = db_session.query(LLMUsageAggregate).all()
    assert log.success is True
    assert log.prompt_tokens_source == "estimated"
    assert log.total_cost_source == "unavailable"
    assert log.raw_response["parse_status"] == "parsed"
    assert log.raw_response["budget_evaluation"]["action"] == "ok"
    assert log.raw_response["usage"]["prompt_tokens_source"] == "estimated"
    assert len(aggregates) == 2


@pytest.mark.asyncio
async def test_decision_engine_logs_parse_failures(test_settings, db_session) -> None:
    provider = MockLLMProvider({"trade_decision": '{"symbol":"BTCUSDT"}'})
    service = DecisionEngineService(test_settings, provider)

    with pytest.raises(ValueError, match="invalid trade decision response"):
        await service.request_decision(db_session, _market_summary())

    log = db_session.query(LLMRequestLog).one()
    assert log.success is True
    assert log.raw_response["parse_status"] == "parse_failed"
    assert "validation error" in log.raw_response["parse_error"].lower()


@pytest.mark.asyncio
async def test_decision_engine_logs_provider_failures(test_settings, db_session) -> None:
    provider = MockLLMProvider(
        {
            "trade_decision": LLMProviderError(
                provider="openai",
                model="gpt-4.1-mini",
                message="rate limit exceeded",
                retryable=True,
                status_code=429,
                error_code="rate_limit_exceeded",
            )
        }
    )
    service = DecisionEngineService(test_settings, provider)

    with pytest.raises(LLMProviderError, match="rate limit exceeded"):
        await service.request_decision(db_session, _market_summary())

    log = db_session.query(LLMRequestLog).one()
    assert log.success is False
    assert log.total_cost_source == "unavailable"
    assert log.error_message == "rate limit exceeded"
    assert log.raw_response["error"]["error_code"] == "rate_limit_exceeded"
