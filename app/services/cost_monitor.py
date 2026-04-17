"""Budget checks and usage summaries."""

from __future__ import annotations

from collections import defaultdict
from enum import StrEnum
from typing import Iterable

from pydantic import BaseModel, Field

from app.core.config import CostConfig


class BudgetAction(StrEnum):
    OK = "ok"
    WARN = "warn"
    DEGRADE = "degrade"
    SUSPEND = "suspend"


class BudgetEvaluation(BaseModel):
    """Result of evaluating one request against provider budgets."""

    action: BudgetAction
    reasons: list[str] = Field(default_factory=list)
    fallback_provider: str | None = None
    fallback_model: str | None = None


class ProviderSummary(BaseModel):
    """Aggregated totals per provider/model."""

    requests: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_cost_usd: float = 0.0


class DailyCostSummary(BaseModel):
    """Rollup used for reports and tests."""

    providers: dict[str, ProviderSummary]


class CostMonitorService:
    """Evaluate budgets and summarize usage logs."""

    def __init__(self, config: CostConfig) -> None:
        self._config = config

    def evaluate_request(
        self,
        *,
        provider: str,
        request_cost_usd: float,
        projected_daily_spend_usd: float,
        projected_monthly_spend_usd: float,
    ) -> BudgetEvaluation:
        """Apply budget-aware degradation rules for one request."""

        budget = self._config.provider_budgets.get(provider)
        if budget is None:
            return BudgetEvaluation(action=BudgetAction.WARN, reasons=["provider budget missing"])

        reasons: list[str] = []
        action = BudgetAction.OK

        if request_cost_usd > self._config.max_cost_per_decision_usd:
            action = BudgetAction.DEGRADE
            reasons.append("request cost exceeds per-decision budget")

        if projected_daily_spend_usd >= budget.daily_budget_usd or projected_monthly_spend_usd >= budget.monthly_budget_usd:
            return BudgetEvaluation(
                action=BudgetAction.SUSPEND,
                reasons=["provider budget exceeded"],
                fallback_provider=self._config.fallback_provider,
                fallback_model=self._config.fallback_model,
            )

        if projected_daily_spend_usd >= budget.daily_budget_usd * self._config.daily_warning_ratio:
            action = BudgetAction.DEGRADE if action == BudgetAction.DEGRADE else BudgetAction.WARN
            reasons.append("daily budget threshold approached")

        if projected_monthly_spend_usd >= budget.monthly_budget_usd * self._config.monthly_warning_ratio:
            action = BudgetAction.DEGRADE if action != BudgetAction.SUSPEND else action
            reasons.append("monthly budget threshold approached")

        return BudgetEvaluation(
            action=action,
            reasons=reasons,
            fallback_provider=self._config.fallback_provider if action in {BudgetAction.DEGRADE, BudgetAction.SUSPEND} else None,
            fallback_model=self._config.fallback_model if action in {BudgetAction.DEGRADE, BudgetAction.SUSPEND} else None,
        )

    def evaluate_provider_spend(
        self,
        *,
        provider: str,
        projected_daily_spend_usd: float,
        projected_monthly_spend_usd: float,
    ) -> BudgetEvaluation:
        """Evaluate aggregate provider spend outside of a single request."""

        return self.evaluate_request(
            provider=provider,
            request_cost_usd=0.0,
            projected_daily_spend_usd=projected_daily_spend_usd,
            projected_monthly_spend_usd=projected_monthly_spend_usd,
        )

    def summarize_logs(self, logs: Iterable[object]) -> DailyCostSummary:
        """Aggregate request totals by provider/model."""

        totals: dict[str, ProviderSummary] = defaultdict(ProviderSummary)
        for log in logs:
            key = f"{log.provider}/{log.model_name}"
            summary = totals[key]
            summary.requests += 1
            summary.prompt_tokens += int(log.prompt_tokens)
            summary.completion_tokens += int(log.completion_tokens)
            summary.total_cost_usd += float(log.total_cost_usd)
        return DailyCostSummary(providers=dict(totals))
