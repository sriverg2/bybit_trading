"""LLM-backed decision engine with strict parsing and request logging."""

from __future__ import annotations

import json
from pathlib import Path
from uuid import uuid4

from pydantic import BaseModel, ValidationError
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
from app.providers.base import LLMProvider
from app.schemas.decision import DecisionCandidate, RegimeClassification
from app.schemas.llm import LLMProviderRequest, LLMProviderResponse
from app.schemas.market import MarketSummary


class DecisionEngineService:
    """Load prompt templates, call a provider, and persist usage."""

    def __init__(self, settings: Settings, provider: LLMProvider) -> None:
        self._settings = settings
        self._provider = provider
        self._llm_config: LLMConfig = settings.runtime.llm
        self._cost_config: CostConfig = settings.runtime.cost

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
        )
        try:
            return RegimeClassification.model_validate_json(provider_result.response.content)
        except ValidationError as exc:
            DECISION_PARSE_FAILURES_TOTAL.inc()
            raise ValueError("invalid regime classification response") from exc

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
        )
        try:
            candidate = DecisionCandidate.model_validate_json(provider_result.response.content)
        except ValidationError as exc:
            DECISION_PARSE_FAILURES_TOTAL.inc()
            raise ValueError("invalid trade decision response") from exc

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
    ) -> "ProviderCallResult":
        system_prompt = system_prompt_path.read_text(encoding="utf-8")
        user_prompt = self._render_template(user_prompt_path.read_text(encoding="utf-8"), render_values)
        request = LLMProviderRequest(
            provider=self._llm_config.primary_provider,
            model=self._llm_config.primary_model,
            purpose=purpose,
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            max_input_tokens=self._cost_config.max_input_tokens_per_request,
            max_output_tokens=self._cost_config.max_output_tokens_per_request,
        )
        with DECISION_LATENCY_SECONDS.time():
            response = await self._provider.generate_json(request)

        request_id = str(uuid4())
        request_log = LLMRequestLog(
            request_id=request_id,
            provider=response.provider,
            model_name=response.model,
            request_purpose=purpose,
            prompt_tokens=response.usage.prompt_tokens,
            completion_tokens=response.usage.completion_tokens,
            total_cost_usd=response.usage.total_cost_usd,
            latency_ms=response.usage.latency_ms,
            max_input_tokens=request.max_input_tokens,
            max_output_tokens=request.max_output_tokens,
            success=True,
            raw_response={"content": response.content},
        )
        session.add(request_log)
        session.commit()

        LLM_INPUT_TOKENS_TOTAL.labels(provider=response.provider, model=response.model).inc(response.usage.prompt_tokens)
        LLM_OUTPUT_TOKENS_TOTAL.labels(provider=response.provider, model=response.model).inc(response.usage.completion_tokens)
        LLM_COST_USD_TOTAL.labels(provider=response.provider, model=response.model).inc(response.usage.total_cost_usd)

        return ProviderCallResult(request_id=request_id, response=response)

    @staticmethod
    def _render_template(template: str, values: dict[str, str]) -> str:
        rendered = template
        for key, value in values.items():
            rendered = rendered.replace(f"{{{{ {key} }}}}", value)
        return rendered

    @staticmethod
    def _market_summary_json(market_summary: MarketSummary) -> str:
        return json.dumps(market_summary.model_dump(mode="json"), indent=2, sort_keys=True)


class ProviderCallResult(BaseModel):
    """Internal wrapper for a logged provider response."""

    request_id: str
    response: LLMProviderResponse
