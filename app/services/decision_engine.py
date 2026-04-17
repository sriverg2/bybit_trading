"""LLM-backed decision engine with strict parsing and request logging."""

from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
from typing import TypeVar
from uuid import uuid4

from pydantic import BaseModel, ValidationError
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.core.config import CostConfig, LLMConfig, Settings
from app.core.metrics import (
    DECISION_LATENCY_SECONDS,
    DECISION_PARSE_FAILURES_TOTAL,
    LLM_COST_USD_TOTAL,
    LLM_INPUT_TOKENS_TOTAL,
    LLM_OUTPUT_TOKENS_TOTAL,
)
from app.db.models.decision import DecisionRecord
from app.db.models.llm import LLMRequestLog
from app.providers.errors import LLMProviderError
from app.providers.base import LLMProvider
from app.schemas.decision import DecisionCandidate, RegimeClassification
from app.schemas.llm import LLMProviderRequest, LLMProviderResponse, ParseStatus
from app.schemas.market import MarketSummary
from app.services.cost_monitor import BudgetEvaluation, CostMonitorService

SchemaT = TypeVar("SchemaT", bound=BaseModel)


class DecisionEngineService:
    """Load prompt templates, call a provider, and persist usage."""

    def __init__(
        self,
        settings: Settings,
        provider: LLMProvider,
        cost_monitor: CostMonitorService | None = None,
    ) -> None:
        self._settings = settings
        self._provider = provider
        self._llm_config: LLMConfig = settings.runtime.llm
        self._cost_config: CostConfig = settings.runtime.cost
        self._cost_monitor = cost_monitor

    async def classify_regime(self, session: Session, market_summary: MarketSummary) -> RegimeClassification:
        """Classify the current market regime with strict JSON validation."""

        provider_result = await self._request(
            purpose="regime_classification",
            session=session,
            system_prompt_path=self._settings.prompt_path(self._llm_config.regime_system_prompt_path),
            user_prompt_path=self._settings.prompt_path(self._llm_config.regime_user_prompt_path),
            render_values={
                "symbol": market_summary.symbol,
                "market_summary_json": self._market_summary_json(market_summary),
            },
            response_schema=RegimeClassification,
        )
        return self._parse_response(
            session=session,
            provider_result=provider_result,
            schema=RegimeClassification,
            error_message="invalid regime classification response",
        )

    async def request_decision(
        self,
        session: Session,
        market_summary: MarketSummary,
    ) -> tuple[DecisionRecord, DecisionCandidate]:
        """Generate and persist a candidate trade decision."""

        provider_result = await self._request(
            purpose="trade_decision",
            session=session,
            system_prompt_path=self._settings.prompt_path(self._llm_config.decision_system_prompt_path),
            user_prompt_path=self._settings.prompt_path(self._llm_config.decision_user_prompt_path),
            render_values={
                "symbol": market_summary.symbol,
                "allowed_strategies": json.dumps(self._settings.runtime.trading.allowed_strategies),
                "market_summary_json": self._market_summary_json(market_summary),
            },
            response_schema=DecisionCandidate,
        )
        candidate = self._parse_response(
            session=session,
            provider_result=provider_result,
            schema=DecisionCandidate,
            error_message="invalid trade decision response",
        )

        request_log = session.query(LLMRequestLog).filter(LLMRequestLog.request_id == provider_result.request_id).one()
        decision = DecisionRecord(
            request_id=request_log.request_id,
            symbol=candidate.symbol,
            regime=candidate.regime.value,
            strategy=candidate.strategy.value,
            action=candidate.action.value,
            confidence=candidate.confidence,
            entry_price_low=candidate.entry_zone[0],
            entry_price_high=candidate.entry_zone[1],
            stop_loss=candidate.stop_loss,
            take_profit=candidate.take_profit,
            requested_leverage=candidate.requested_leverage,
            reason_summary=candidate.reason_summary,
            prompt_version=f"{Path(self._llm_config.decision_system_prompt_path).name}:{Path(self._llm_config.decision_user_prompt_path).name}",
            provider=provider_result.response.provider,
            model_name=provider_result.response.model,
            raw_response=json.loads(provider_result.response.content),
        )
        session.add(decision)
        session.commit()
        session.refresh(decision)
        request_log.decision_id = decision.decision_id
        session.commit()
        return decision, candidate

    async def _request(
        self,
        *,
        purpose: str,
        session: Session,
        system_prompt_path: Path,
        user_prompt_path: Path,
        render_values: dict[str, str],
        response_schema: type[BaseModel],
    ) -> "ProviderCallResult":
        system_prompt = system_prompt_path.read_text(encoding="utf-8")
        user_prompt = self._render_template(user_prompt_path.read_text(encoding="utf-8"), render_values)
        request_id = str(uuid4())
        request = LLMProviderRequest(
            provider=self._llm_config.primary_provider,
            model=self._llm_config.primary_model,
            purpose=purpose,
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            max_input_tokens=self._cost_config.max_input_tokens_per_request,
            max_output_tokens=self._cost_config.max_output_tokens_per_request,
            json_schema=response_schema.model_json_schema(),
            schema_name=response_schema.__name__,
        )
        try:
            with DECISION_LATENCY_SECONDS.time():
                response = await self._provider.generate_json(request)
        except LLMProviderError as exc:
            self._log_provider_failure(session=session, request_id=request_id, request=request, error=exc)
            raise
        except Exception as exc:
            normalized_error = LLMProviderError(
                provider=request.provider,
                model=request.model,
                message="unexpected provider failure",
                retryable=False,
                error_code="unexpected_error",
                raw_error={"error": str(exc)},
            )
            self._log_provider_failure(session=session, request_id=request_id, request=request, error=normalized_error)
            raise

        request_log = self._log_provider_success(
            session=session,
            request_id=request_id,
            request=request,
            response=response,
        )
        budget_evaluation = self._evaluate_budget_hook(session=session, request_log=request_log)

        LLM_INPUT_TOKENS_TOTAL.labels(provider=response.provider, model=response.model).inc(response.usage.prompt_tokens)
        LLM_OUTPUT_TOKENS_TOTAL.labels(provider=response.provider, model=response.model).inc(response.usage.completion_tokens)
        LLM_COST_USD_TOTAL.labels(provider=response.provider, model=response.model).inc(response.usage.total_cost_usd)

        return ProviderCallResult(request_id=request_id, response=response, budget_evaluation=budget_evaluation)

    @staticmethod
    def _render_template(template: str, values: dict[str, str]) -> str:
        rendered = template
        for key, value in values.items():
            rendered = rendered.replace(f"{{{{ {key} }}}}", value)
        return rendered

    @staticmethod
    def _market_summary_json(market_summary: MarketSummary) -> str:
        return json.dumps(market_summary.model_dump(mode="json"), indent=2, sort_keys=True)

    def _parse_response(
        self,
        *,
        session: Session,
        provider_result: "ProviderCallResult",
        schema: type[SchemaT],
        error_message: str,
    ) -> SchemaT:
        try:
            parsed = schema.model_validate_json(provider_result.response.content)
        except ValidationError as exc:
            self._mark_parse_outcome(
                session=session,
                request_id=provider_result.request_id,
                parse_status=ParseStatus.PARSE_FAILED,
                parse_error=str(exc),
            )
            DECISION_PARSE_FAILURES_TOTAL.inc()
            raise ValueError(error_message) from exc

        self._mark_parse_outcome(
            session=session,
            request_id=provider_result.request_id,
            parse_status=ParseStatus.PARSED,
            parse_error=None,
        )
        return parsed

    def _log_provider_success(
        self,
        *,
        session: Session,
        request_id: str,
        request: LLMProviderRequest,
        response: LLMProviderResponse,
    ) -> LLMRequestLog:
        request_log = LLMRequestLog(
            request_id=request_id,
            provider=response.provider,
            model_name=response.model,
            request_purpose=request.purpose,
            prompt_tokens=response.usage.prompt_tokens,
            completion_tokens=response.usage.completion_tokens,
            total_cost_usd=response.usage.total_cost_usd,
            latency_ms=response.usage.latency_ms,
            max_input_tokens=request.max_input_tokens,
            max_output_tokens=request.max_output_tokens,
            success=True,
            raw_response={
                "response_id": response.response_id,
                "finish_reason": response.finish_reason,
                "content": response.content,
                "provider_payload": response.raw_response,
                "usage": response.usage.model_dump(mode="json"),
                "parse_status": ParseStatus.NOT_ATTEMPTED.value,
                "parse_error": None,
            },
        )
        session.add(request_log)
        session.commit()
        return request_log

    def _log_provider_failure(
        self,
        *,
        session: Session,
        request_id: str,
        request: LLMProviderRequest,
        error: LLMProviderError,
    ) -> None:
        request_log = LLMRequestLog(
            request_id=request_id,
            provider=error.provider,
            model_name=error.model or request.model,
            request_purpose=request.purpose,
            prompt_tokens=0,
            completion_tokens=0,
            total_cost_usd=0.0,
            latency_ms=error.latency_ms,
            max_input_tokens=request.max_input_tokens,
            max_output_tokens=request.max_output_tokens,
            success=False,
            error_message=error.message,
            raw_response={
                "error": {
                    "message": error.message,
                    "retryable": error.retryable,
                    "status_code": error.status_code,
                    "error_code": error.error_code,
                    "details": error.raw_error,
                },
                "parse_status": ParseStatus.NOT_ATTEMPTED.value,
                "parse_error": None,
            },
        )
        session.add(request_log)
        session.commit()

    def _mark_parse_outcome(
        self,
        *,
        session: Session,
        request_id: str,
        parse_status: ParseStatus,
        parse_error: str | None,
    ) -> None:
        request_log = session.query(LLMRequestLog).filter(LLMRequestLog.request_id == request_id).one()
        raw_response = dict(request_log.raw_response)
        raw_response["parse_status"] = parse_status.value
        raw_response["parse_error"] = parse_error
        request_log.raw_response = raw_response
        session.commit()

    def _evaluate_budget_hook(
        self,
        *,
        session: Session,
        request_log: LLMRequestLog,
    ) -> BudgetEvaluation | None:
        if self._cost_monitor is None:
            return None

        now = datetime.now(timezone.utc)
        day_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
        month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        projected_daily_spend_usd = self._provider_spend_since(
            session=session,
            provider=request_log.provider,
            start_time=day_start,
        )
        projected_monthly_spend_usd = self._provider_spend_since(
            session=session,
            provider=request_log.provider,
            start_time=month_start,
        )
        evaluation = self._cost_monitor.evaluate_request(
            provider=request_log.provider,
            request_cost_usd=request_log.total_cost_usd,
            projected_daily_spend_usd=projected_daily_spend_usd,
            projected_monthly_spend_usd=projected_monthly_spend_usd,
        )
        raw_response = dict(request_log.raw_response)
        raw_response["budget_evaluation"] = evaluation.model_dump(mode="json")
        request_log.raw_response = raw_response
        session.commit()
        return evaluation

    @staticmethod
    def _provider_spend_since(
        *,
        session: Session,
        provider: str,
        start_time: datetime,
    ) -> float:
        total = (
            session.query(func.coalesce(func.sum(LLMRequestLog.total_cost_usd), 0.0))
            .filter(LLMRequestLog.provider == provider)
            .filter(LLMRequestLog.success.is_(True))
            .filter(LLMRequestLog.created_at >= start_time)
            .scalar()
        )
        return float(total or 0.0)


class ProviderCallResult(BaseModel):
    """Internal wrapper for a logged provider response."""

    request_id: str
    response: LLMProviderResponse
    budget_evaluation: BudgetEvaluation | None = None
