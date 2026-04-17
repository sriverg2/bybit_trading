from __future__ import annotations

from datetime import UTC, datetime

from app.core.config import CostConfig, ProviderBudgetConfig
from app.db.models.llm import LLMRequestLog, LLMUsageAggregate
from app.schemas.llm import AccountingSource
from app.services.cost_monitor import AggregationPeriod, BudgetAction, BudgetEvaluation, CostMonitorService


def test_cost_monitor_rolls_up_daily_and_monthly_aggregates_by_provider_model_and_purpose(db_session) -> None:
    observed_at = datetime(2026, 4, 17, 12, 30, tzinfo=UTC)
    db_session.add_all(
        [
            LLMRequestLog(
                request_id="req-1",
                provider="openai",
                model_name="gpt-4.1-mini",
                request_purpose="trade_decision",
                prompt_tokens=100,
                prompt_tokens_source=AccountingSource.PROVIDER.value,
                completion_tokens=20,
                completion_tokens_source=AccountingSource.PROVIDER.value,
                total_cost_usd=0.12,
                total_cost_source=AccountingSource.ESTIMATED.value,
                latency_ms=50,
                max_input_tokens=500,
                max_output_tokens=200,
                success=True,
                raw_response={},
                created_at=observed_at,
                updated_at=observed_at,
            ),
            LLMRequestLog(
                request_id="req-2",
                provider="openai",
                model_name="gpt-4.1-mini",
                request_purpose="regime_classification",
                prompt_tokens=80,
                prompt_tokens_source=AccountingSource.PROVIDER.value,
                completion_tokens=10,
                completion_tokens_source=AccountingSource.PROVIDER.value,
                total_cost_usd=0.08,
                total_cost_source=AccountingSource.PROVIDER.value,
                latency_ms=40,
                max_input_tokens=500,
                max_output_tokens=200,
                success=True,
                raw_response={},
                created_at=observed_at,
                updated_at=observed_at,
            ),
            LLMRequestLog(
                request_id="req-3",
                provider="openrouter",
                model_name="openai/gpt-4.1-mini",
                request_purpose="trade_decision",
                prompt_tokens=0,
                prompt_tokens_source=AccountingSource.UNAVAILABLE.value,
                completion_tokens=0,
                completion_tokens_source=AccountingSource.UNAVAILABLE.value,
                total_cost_usd=0.0,
                total_cost_source=AccountingSource.UNAVAILABLE.value,
                latency_ms=30,
                max_input_tokens=500,
                max_output_tokens=200,
                success=False,
                error_message="provider failed",
                raw_response={},
                created_at=observed_at,
                updated_at=observed_at,
            ),
        ]
    )
    db_session.commit()

    service = CostMonitorService(CostConfig())
    service.sync_aggregate_windows(db_session, observed_at)
    db_session.commit()

    daily_rows = (
        db_session.query(LLMUsageAggregate)
        .filter(
            LLMUsageAggregate.period_kind == AggregationPeriod.DAILY.value,
            LLMUsageAggregate.window_start == observed_at.replace(hour=0, minute=0, second=0, microsecond=0),
        )
        .order_by(LLMUsageAggregate.provider, LLMUsageAggregate.request_purpose)
        .all()
    )
    monthly_rows = (
        db_session.query(LLMUsageAggregate)
        .filter(
            LLMUsageAggregate.period_kind == AggregationPeriod.MONTHLY.value,
            LLMUsageAggregate.window_start == observed_at.replace(day=1, hour=0, minute=0, second=0, microsecond=0),
        )
        .order_by(LLMUsageAggregate.provider, LLMUsageAggregate.request_purpose)
        .all()
    )

    assert len(daily_rows) == 3
    assert len(monthly_rows) == 3

    trade_row = next(
        row
        for row in daily_rows
        if row.provider == "openai" and row.model_name == "gpt-4.1-mini" and row.request_purpose == "trade_decision"
    )
    assert trade_row.request_count == 1
    assert trade_row.success_count == 1
    assert trade_row.failure_count == 0
    assert trade_row.total_cost_usd == 0.12
    assert trade_row.provider_cost_usd == 0.0
    assert trade_row.estimated_cost_usd == 0.12
    assert trade_row.estimated_cost_request_count == 1

    failed_row = next(
        row
        for row in daily_rows
        if row.provider == "openrouter" and row.request_purpose == "trade_decision"
    )
    assert failed_row.request_count == 1
    assert failed_row.success_count == 0
    assert failed_row.failure_count == 1
    assert failed_row.unavailable_cost_request_count == 1


def test_cost_monitor_threshold_breaches_and_request_limit() -> None:
    config = CostConfig(
        max_cost_per_decision_usd=0.5,
        provider_budgets={"openai": ProviderBudgetConfig(daily_budget_usd=10.0, monthly_budget_usd=100.0)},
    )
    service = CostMonitorService(config)

    degrade = service.evaluate_request(
        provider="openai",
        request_cost_usd=0.75,
        projected_daily_spend_usd=2.0,
        projected_monthly_spend_usd=20.0,
    )
    suspend = service.evaluate_provider_spend(
        provider="openai",
        projected_daily_spend_usd=10.0,
        projected_monthly_spend_usd=20.0,
    )

    assert degrade.action == BudgetAction.DEGRADE
    assert "request cost exceeds per-request budget" in degrade.reasons
    assert degrade.fallback_provider == config.fallback_provider
    assert suspend.action == BudgetAction.SUSPEND
    assert "daily spend threshold exceeded" in suspend.reasons


def test_cost_monitor_recommends_fallback_for_primary_model() -> None:
    service = CostMonitorService(CostConfig())

    decision = service.build_primary_model_decision(
        primary_provider="openai",
        primary_model="gpt-4.1",
        provider_evaluations={
            "openai": BudgetEvaluation(
                action=BudgetAction.DEGRADE,
                reasons=["request cost exceeds per-request budget"],
                fallback_provider="openrouter",
                fallback_model="openai/gpt-4.1-mini",
            ),
            "openrouter": BudgetEvaluation(action=BudgetAction.OK),
        },
    )

    assert decision.can_continue is False
    assert decision.action == BudgetAction.DEGRADE
    assert decision.recommended_provider == "openrouter"
    assert decision.recommended_model == "openai/gpt-4.1-mini"


def test_cost_monitor_degrades_on_low_openrouter_credits() -> None:
    service = CostMonitorService(
        CostConfig(
            openrouter_low_credits_threshold_usd=3.0,
            provider_budgets={"openrouter": ProviderBudgetConfig(daily_budget_usd=10.0, monthly_budget_usd=100.0)},
        )
    )

    evaluation = service.evaluate_provider_spend(
        provider="openrouter",
        projected_daily_spend_usd=1.0,
        projected_monthly_spend_usd=5.0,
        remaining_credits_usd=2.5,
    )

    assert evaluation.action == BudgetAction.DEGRADE
    assert "openrouter credits below low threshold" in evaluation.reasons
