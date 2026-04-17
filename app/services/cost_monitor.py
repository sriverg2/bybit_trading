"""Budget checks, usage rollups, and provider credits monitoring."""

from __future__ import annotations

from collections import defaultdict
from datetime import UTC, datetime, timedelta
from enum import StrEnum
import logging
from typing import Iterable, Mapping, Protocol

from pydantic import BaseModel, Field
from sqlalchemy import case, func
from sqlalchemy.orm import Session

from app.core.config import CostConfig
from app.db.models.llm import LLMRequestLog, LLMUsageAggregate, ProviderCreditSnapshot
from app.providers.errors import LLMProviderError
from app.schemas.cost import ProviderCreditBalance
from app.schemas.llm import AccountingSource

LOGGER = logging.getLogger(__name__)


class AggregationPeriod(StrEnum):
    """Supported materialized cost windows."""

    DAILY = "daily"
    MONTHLY = "monthly"


class BudgetAction(StrEnum):
    """Deterministic budget control states."""

    OK = "ok"
    WARN = "warn"
    DEGRADE = "degrade"
    SUSPEND = "suspend"


class BudgetEvaluation(BaseModel):
    """Result of evaluating budget and credits policy for a provider."""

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


class ProviderSpendSnapshot(BaseModel):
    """Current spend view for one provider."""

    provider: str
    daily_spend_usd: float = 0.0
    monthly_spend_usd: float = 0.0
    daily_unavailable_cost_requests: int = 0
    monthly_unavailable_cost_requests: int = 0
    remaining_credits_usd: float | None = None


class PrimaryModelDecision(BaseModel):
    """Answer for whether the configured primary model should continue."""

    provider: str
    model: str
    can_continue: bool
    action: BudgetAction
    reasons: list[str] = Field(default_factory=list)
    recommended_provider: str | None = None
    recommended_model: str | None = None


class UsageAggregateRow(BaseModel):
    """One provider/model/purpose aggregate row."""

    period_kind: AggregationPeriod
    window_start: datetime
    window_end: datetime
    provider: str
    model_name: str
    request_purpose: str
    request_count: int = 0
    success_count: int = 0
    failure_count: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_cost_usd: float = 0.0
    provider_cost_usd: float = 0.0
    estimated_cost_usd: float = 0.0
    provider_cost_request_count: int = 0
    estimated_cost_request_count: int = 0
    unavailable_cost_request_count: int = 0


class OpenRouterCreditsClient(Protocol):
    """Transport contract for provider credit polling."""

    async def fetch_credits(self) -> ProviderCreditBalance:
        """Return the latest normalized OpenRouter credit balance."""


class CostMonitorService:
    """Evaluate budgets, persist rollups, and poll provider credits."""

    _ACTION_PRIORITY: dict[BudgetAction, int] = {
        BudgetAction.OK: 0,
        BudgetAction.WARN: 1,
        BudgetAction.DEGRADE: 2,
        BudgetAction.SUSPEND: 3,
    }

    def __init__(
        self,
        config: CostConfig,
        *,
        openrouter_credits_client: OpenRouterCreditsClient | None = None,
    ) -> None:
        self._config = config
        self._openrouter_credits_client = openrouter_credits_client

    def evaluate_request(
        self,
        *,
        provider: str,
        request_cost_usd: float,
        projected_daily_spend_usd: float,
        projected_monthly_spend_usd: float,
        remaining_credits_usd: float | None = None,
    ) -> BudgetEvaluation:
        """Apply deterministic cost policy for one request."""

        evaluation = self.evaluate_provider_spend(
            provider=provider,
            projected_daily_spend_usd=projected_daily_spend_usd,
            projected_monthly_spend_usd=projected_monthly_spend_usd,
            remaining_credits_usd=remaining_credits_usd,
        )
        action = evaluation.action
        reasons = list(evaluation.reasons)

        if request_cost_usd > self._config.max_cost_per_decision_usd:
            action = self._escalate(action, BudgetAction.DEGRADE)
            reasons.append("request cost exceeds per-request budget")

        return self._finalize_evaluation(provider=provider, action=action, reasons=reasons)

    def evaluate_provider_spend(
        self,
        *,
        provider: str,
        projected_daily_spend_usd: float,
        projected_monthly_spend_usd: float,
        remaining_credits_usd: float | None = None,
    ) -> BudgetEvaluation:
        """Evaluate aggregate provider spend outside of a single request."""

        budget = self._config.provider_budgets.get(provider)
        action = BudgetAction.OK
        reasons: list[str] = []

        if budget is None:
            action = self._escalate(action, BudgetAction.WARN)
            reasons.append("provider budget missing")
        else:
            if projected_daily_spend_usd >= budget.daily_budget_usd:
                action = self._escalate(action, BudgetAction.SUSPEND)
                reasons.append("daily spend threshold exceeded")
            elif projected_daily_spend_usd >= budget.daily_budget_usd * self._config.daily_warning_ratio:
                action = self._escalate(action, BudgetAction.WARN)
                reasons.append("daily spend threshold approached")

            if projected_monthly_spend_usd >= budget.monthly_budget_usd:
                action = self._escalate(action, BudgetAction.SUSPEND)
                reasons.append("monthly spend threshold exceeded")
            elif projected_monthly_spend_usd >= budget.monthly_budget_usd * self._config.monthly_warning_ratio:
                action = self._escalate(action, BudgetAction.WARN)
                reasons.append("monthly spend threshold approached")

        if provider == "openrouter" and remaining_credits_usd is not None:
            if remaining_credits_usd <= 0.0:
                action = self._escalate(action, BudgetAction.SUSPEND)
                reasons.append("openrouter credits exhausted")
            elif remaining_credits_usd <= self._config.openrouter_low_credits_threshold_usd:
                action = self._escalate(action, BudgetAction.DEGRADE)
                reasons.append("openrouter credits below low threshold")

        return self._finalize_evaluation(provider=provider, action=action, reasons=reasons)

    def build_primary_model_decision(
        self,
        *,
        primary_provider: str,
        primary_model: str,
        provider_evaluations: Mapping[str, BudgetEvaluation],
    ) -> PrimaryModelDecision:
        """Return a simple yes/no recommendation for the configured primary model."""

        evaluation = provider_evaluations.get(primary_provider, BudgetEvaluation(action=BudgetAction.OK))
        recommended_provider = evaluation.fallback_provider
        recommended_model = evaluation.fallback_model

        if recommended_provider and recommended_model:
            fallback_evaluation = provider_evaluations.get(recommended_provider)
            if fallback_evaluation is not None and fallback_evaluation.action == BudgetAction.SUSPEND:
                recommended_provider = None
                recommended_model = None

        return PrimaryModelDecision(
            provider=primary_provider,
            model=primary_model,
            can_continue=evaluation.action in {BudgetAction.OK, BudgetAction.WARN},
            action=evaluation.action,
            reasons=list(evaluation.reasons),
            recommended_provider=recommended_provider,
            recommended_model=recommended_model,
        )

    def sync_request_accounting(self, session: Session, request_log: LLMRequestLog) -> None:
        """Refresh the daily and monthly rollups touched by one request log."""

        created_at = request_log.created_at
        if created_at.tzinfo is None:
            created_at = created_at.replace(tzinfo=UTC)
        self.sync_aggregate_windows(session, created_at)

    def sync_aggregate_windows(self, session: Session, observed_at: datetime) -> None:
        """Rebuild the daily and monthly rollups for one timestamp."""

        for period_kind, window_start, window_end in self._aggregate_windows(observed_at):
            self.sync_aggregate_window(session, period_kind=period_kind, window_start=window_start, window_end=window_end)

    def sync_aggregate_window(
        self,
        session: Session,
        *,
        period_kind: AggregationPeriod,
        window_start: datetime,
        window_end: datetime,
    ) -> None:
        """Rebuild one aggregate window from request logs."""

        grouped_rows = (
            session.query(
                LLMRequestLog.provider.label("provider"),
                LLMRequestLog.model_name.label("model_name"),
                LLMRequestLog.request_purpose.label("request_purpose"),
                func.count(LLMRequestLog.id).label("request_count"),
                func.coalesce(func.sum(case((LLMRequestLog.success.is_(True), 1), else_=0)), 0).label("success_count"),
                func.coalesce(func.sum(case((LLMRequestLog.success.is_(False), 1), else_=0)), 0).label("failure_count"),
                func.coalesce(func.sum(LLMRequestLog.prompt_tokens), 0).label("prompt_tokens"),
                func.coalesce(func.sum(LLMRequestLog.completion_tokens), 0).label("completion_tokens"),
                func.coalesce(func.sum(LLMRequestLog.total_cost_usd), 0.0).label("total_cost_usd"),
                func.coalesce(
                    func.sum(
                        case(
                            (LLMRequestLog.total_cost_source == AccountingSource.PROVIDER.value, LLMRequestLog.total_cost_usd),
                            else_=0.0,
                        )
                    ),
                    0.0,
                ).label("provider_cost_usd"),
                func.coalesce(
                    func.sum(
                        case(
                            (
                                LLMRequestLog.total_cost_source == AccountingSource.ESTIMATED.value,
                                LLMRequestLog.total_cost_usd,
                            ),
                            else_=0.0,
                        )
                    ),
                    0.0,
                ).label("estimated_cost_usd"),
                func.coalesce(
                    func.sum(
                        case((LLMRequestLog.total_cost_source == AccountingSource.PROVIDER.value, 1), else_=0)
                    ),
                    0,
                ).label("provider_cost_request_count"),
                func.coalesce(
                    func.sum(
                        case((LLMRequestLog.total_cost_source == AccountingSource.ESTIMATED.value, 1), else_=0)
                    ),
                    0,
                ).label("estimated_cost_request_count"),
                func.coalesce(
                    func.sum(
                        case((LLMRequestLog.total_cost_source == AccountingSource.UNAVAILABLE.value, 1), else_=0)
                    ),
                    0,
                ).label("unavailable_cost_request_count"),
            )
            .filter(LLMRequestLog.created_at >= window_start, LLMRequestLog.created_at < window_end)
            .group_by(LLMRequestLog.provider, LLMRequestLog.model_name, LLMRequestLog.request_purpose)
            .all()
        )

        aggregate_rows: dict[tuple[str, str, str], UsageAggregateRow] = {}
        for row in grouped_rows:
            key = (str(row.provider), str(row.model_name), str(row.request_purpose))
            aggregate_rows[key] = UsageAggregateRow(
                period_kind=period_kind,
                window_start=window_start,
                window_end=window_end,
                provider=key[0],
                model_name=key[1],
                request_purpose=key[2],
                request_count=int(row.request_count or 0),
                success_count=int(row.success_count or 0),
                failure_count=int(row.failure_count or 0),
                prompt_tokens=int(row.prompt_tokens or 0),
                completion_tokens=int(row.completion_tokens or 0),
                total_cost_usd=float(row.total_cost_usd or 0.0),
                provider_cost_usd=float(row.provider_cost_usd or 0.0),
                estimated_cost_usd=float(row.estimated_cost_usd or 0.0),
                provider_cost_request_count=int(row.provider_cost_request_count or 0),
                estimated_cost_request_count=int(row.estimated_cost_request_count or 0),
                unavailable_cost_request_count=int(row.unavailable_cost_request_count or 0),
            )

        existing_rows = (
            session.query(LLMUsageAggregate)
            .filter(
                LLMUsageAggregate.period_kind == period_kind.value,
                LLMUsageAggregate.window_start == window_start,
            )
            .all()
        )
        existing_by_key = {
            (row.provider, row.model_name, row.request_purpose): row
            for row in existing_rows
        }

        for key, aggregate_row in aggregate_rows.items():
            record = existing_by_key.get(key)
            if record is None:
                record = LLMUsageAggregate(
                    period_kind=aggregate_row.period_kind.value,
                    window_start=aggregate_row.window_start,
                    window_end=aggregate_row.window_end,
                    provider=aggregate_row.provider,
                    model_name=aggregate_row.model_name,
                    request_purpose=aggregate_row.request_purpose,
                )
                session.add(record)
            self._apply_aggregate_row(record, aggregate_row)

        for key, record in existing_by_key.items():
            if key not in aggregate_rows:
                session.delete(record)

    def provider_spend_snapshot(
        self,
        session: Session,
        *,
        provider: str,
        observed_at: datetime | None = None,
    ) -> ProviderSpendSnapshot:
        """Return current provider spend totals and latest known credits."""

        moment = observed_at or datetime.now(UTC)
        daily_window_start = self._day_start(moment)
        monthly_window_start = self._month_start(moment)

        daily_spend_usd, daily_unavailable = self._provider_period_totals(
            session,
            provider=provider,
            period_kind=AggregationPeriod.DAILY,
            window_start=daily_window_start,
        )
        monthly_spend_usd, monthly_unavailable = self._provider_period_totals(
            session,
            provider=provider,
            period_kind=AggregationPeriod.MONTHLY,
            window_start=monthly_window_start,
        )

        remaining_credits_usd: float | None = None
        if provider == "openrouter":
            latest_snapshot = self.latest_credit_snapshot(session, provider="openrouter", success_only=True)
            if latest_snapshot is not None:
                remaining_credits_usd = latest_snapshot.remaining_credits_usd

        return ProviderSpendSnapshot(
            provider=provider,
            daily_spend_usd=daily_spend_usd,
            monthly_spend_usd=monthly_spend_usd,
            daily_unavailable_cost_requests=daily_unavailable,
            monthly_unavailable_cost_requests=monthly_unavailable,
            remaining_credits_usd=remaining_credits_usd,
        )

    async def poll_openrouter_credits(self, session: Session) -> ProviderCreditSnapshot | None:
        """Fetch and persist one OpenRouter credit snapshot."""

        if not self._config.openrouter_credits_polling_enabled or self._openrouter_credits_client is None:
            return None

        try:
            balance = await self._openrouter_credits_client.fetch_credits()
        except LLMProviderError as exc:
            LOGGER.warning("OpenRouter credits polling failed: %s", exc.message)
            snapshot = ProviderCreditSnapshot(
                provider="openrouter",
                latency_ms=exc.latency_ms,
                success=False,
                error_message=exc.message,
                raw_payload={"error": exc.raw_error},
            )
            session.add(snapshot)
            session.flush()
            return snapshot
        except Exception as exc:  # pragma: no cover - defensive branch
            LOGGER.warning("OpenRouter credits polling failed unexpectedly: %s", exc)
            snapshot = ProviderCreditSnapshot(
                provider="openrouter",
                success=False,
                error_message="unexpected credits polling failure",
                raw_payload={"error": str(exc)},
            )
            session.add(snapshot)
            session.flush()
            return snapshot

        snapshot = ProviderCreditSnapshot(
            provider=balance.provider,
            total_credits_usd=balance.total_credits_usd,
            total_usage_usd=balance.total_usage_usd,
            remaining_credits_usd=balance.remaining_credits_usd,
            latency_ms=balance.latency_ms,
            success=True,
            raw_payload=balance.raw_payload,
        )
        session.add(snapshot)
        session.flush()
        return snapshot

    def latest_credit_snapshot(
        self,
        session: Session,
        *,
        provider: str,
        success_only: bool = False,
    ) -> ProviderCreditSnapshot | None:
        """Return the latest provider credit snapshot."""

        query = session.query(ProviderCreditSnapshot).filter(ProviderCreditSnapshot.provider == provider)
        if success_only:
            query = query.filter(ProviderCreditSnapshot.success.is_(True))
        return query.order_by(ProviderCreditSnapshot.created_at.desc()).first()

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

    def _provider_period_totals(
        self,
        session: Session,
        *,
        provider: str,
        period_kind: AggregationPeriod,
        window_start: datetime,
    ) -> tuple[float, int]:
        totals = (
            session.query(
                func.coalesce(func.sum(LLMUsageAggregate.total_cost_usd), 0.0),
                func.coalesce(func.sum(LLMUsageAggregate.unavailable_cost_request_count), 0),
            )
            .filter(
                LLMUsageAggregate.period_kind == period_kind.value,
                LLMUsageAggregate.window_start == window_start,
                LLMUsageAggregate.provider == provider,
            )
            .one()
        )
        return float(totals[0] or 0.0), int(totals[1] or 0)

    def _finalize_evaluation(
        self,
        *,
        provider: str,
        action: BudgetAction,
        reasons: list[str],
    ) -> BudgetEvaluation:
        deduped_reasons = list(dict.fromkeys(reasons))
        fallback_provider, fallback_model = self._fallback_recommendation(
            provider=provider,
            action=action,
            reasons=deduped_reasons,
        )
        return BudgetEvaluation(
            action=action,
            reasons=deduped_reasons,
            fallback_provider=fallback_provider,
            fallback_model=fallback_model,
        )

    def _fallback_recommendation(
        self,
        *,
        provider: str,
        action: BudgetAction,
        reasons: list[str],
    ) -> tuple[str | None, str | None]:
        if action not in {BudgetAction.DEGRADE, BudgetAction.SUSPEND}:
            return None, None

        hard_provider_limit = {
            "daily spend threshold exceeded",
            "monthly spend threshold exceeded",
            "openrouter credits exhausted",
        }
        if self._config.fallback_provider == provider and any(reason in hard_provider_limit for reason in reasons):
            return None, None
        return self._config.fallback_provider, self._config.fallback_model

    @classmethod
    def _escalate(cls, current: BudgetAction, candidate: BudgetAction) -> BudgetAction:
        if cls._ACTION_PRIORITY[candidate] > cls._ACTION_PRIORITY[current]:
            return candidate
        return current

    @classmethod
    def _aggregate_windows(cls, observed_at: datetime) -> tuple[tuple[AggregationPeriod, datetime, datetime], ...]:
        day_start = cls._day_start(observed_at)
        month_start = cls._month_start(observed_at)
        return (
            (AggregationPeriod.DAILY, day_start, day_start + timedelta(days=1)),
            (AggregationPeriod.MONTHLY, month_start, cls._next_month_start(month_start)),
        )

    @staticmethod
    def _day_start(observed_at: datetime) -> datetime:
        return observed_at.astimezone(UTC).replace(hour=0, minute=0, second=0, microsecond=0)

    @staticmethod
    def _month_start(observed_at: datetime) -> datetime:
        return observed_at.astimezone(UTC).replace(day=1, hour=0, minute=0, second=0, microsecond=0)

    @staticmethod
    def _next_month_start(month_start: datetime) -> datetime:
        if month_start.month == 12:
            return month_start.replace(year=month_start.year + 1, month=1)
        return month_start.replace(month=month_start.month + 1)

    @staticmethod
    def _apply_aggregate_row(record: LLMUsageAggregate, aggregate_row: UsageAggregateRow) -> None:
        record.window_end = aggregate_row.window_end
        record.request_count = aggregate_row.request_count
        record.success_count = aggregate_row.success_count
        record.failure_count = aggregate_row.failure_count
        record.prompt_tokens = aggregate_row.prompt_tokens
        record.completion_tokens = aggregate_row.completion_tokens
        record.total_cost_usd = aggregate_row.total_cost_usd
        record.provider_cost_usd = aggregate_row.provider_cost_usd
        record.estimated_cost_usd = aggregate_row.estimated_cost_usd
        record.provider_cost_request_count = aggregate_row.provider_cost_request_count
        record.estimated_cost_request_count = aggregate_row.estimated_cost_request_count
        record.unavailable_cost_request_count = aggregate_row.unavailable_cost_request_count
