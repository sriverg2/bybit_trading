from __future__ import annotations

from app.core.config import CostConfig, ProviderBudgetConfig
from app.services.cost_monitor import BudgetAction, CostMonitorService


def test_cost_monitor_warns_and_suspends_when_thresholds_are_hit() -> None:
    config = CostConfig(
        max_cost_per_decision_usd=0.5,
        provider_budgets={"openai": ProviderBudgetConfig(daily_budget_usd=10, monthly_budget_usd=100)},
    )
    service = CostMonitorService(config)
    warning = service.evaluate_request(
        provider="openai",
        request_cost_usd=0.1,
        projected_daily_spend_usd=8.5,
        projected_monthly_spend_usd=60,
    )
    suspended = service.evaluate_request(
        provider="openai",
        request_cost_usd=0.1,
        projected_daily_spend_usd=10.0,
        projected_monthly_spend_usd=60,
    )
    assert warning.action == BudgetAction.WARN
    assert suspended.action == BudgetAction.SUSPEND

