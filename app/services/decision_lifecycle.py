"""Decision lifecycle orchestration across model, risk, and execution layers."""

from __future__ import annotations

from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.metrics import SIGNALS_TOTAL
from app.db.models.decision import DecisionRecord
from app.db.models.paper import PaperPosition
from app.schemas.market import MarketSummary, SymbolMarketSnapshot
from app.schemas.risk import RiskContext
from app.services.decision_engine import DecisionEngineService
from app.services.paper_executor import PaperExecutorService
from app.services.risk_guard import RiskGuardService
from app.services.supervisor import SupervisorService
from app.services.telegram_notifier import TelegramNotifierService


class DecisionLifecycleResult(BaseModel):
    """High-level outcome for one decision cycle."""

    decision_id: str
    risk_accepted: bool
    reasons: list[str] = Field(default_factory=list)
    position_id: str | None = None


class DecisionLifecycleService:
    """Coordinate a single trade-decision pass."""

    def __init__(
        self,
        *,
        decision_engine: DecisionEngineService,
        risk_guard: RiskGuardService,
        paper_executor: PaperExecutorService,
        supervisor: SupervisorService,
        notifier: TelegramNotifierService,
    ) -> None:
        self._decision_engine = decision_engine
        self._risk_guard = risk_guard
        self._paper_executor = paper_executor
        self._supervisor = supervisor
        self._notifier = notifier

    async def evaluate_symbol(
        self,
        *,
        session: Session,
        market_summary: MarketSummary,
        risk_context: RiskContext,
        market_snapshot: SymbolMarketSnapshot | None = None,
    ) -> DecisionLifecycleResult:
        """Generate, validate, and optionally execute one decision."""

        admission = self._supervisor.check_signal_admission(session, market_snapshot=market_snapshot)
        if not admission.allowed:
            return DecisionLifecycleResult(
                decision_id="supervisor_blocked",
                risk_accepted=False,
                reasons=admission.reasons or ["decisioning paused"],
            )

        decision_lock = self._supervisor.try_acquire_symbol_decision_lock(market_summary.symbol)
        if decision_lock is None:
            return DecisionLifecycleResult(
                decision_id="symbol_locked",
                risk_accepted=False,
                reasons=[f"{market_summary.symbol} decision already in progress"],
            )

        try:
            decision_record, candidate = await self._decision_engine.request_decision(session, market_summary)
            evaluation = self._risk_guard.evaluate(candidate, risk_context)
            decision_record.approved_leverage = evaluation.approved_leverage
            decision_record.risk_status = "accepted" if evaluation.accepted else "rejected"
            decision_record.rejection_reasons = evaluation.reasons
            session.commit()
            SIGNALS_TOTAL.labels(
                outcome=decision_record.risk_status,
                symbol=decision_record.symbol,
                action=decision_record.action,
            ).inc()

            if not evaluation.accepted:
                await self._notifier.send_rejected_signal(decision_record, evaluation.reasons)
                return DecisionLifecycleResult(
                    decision_id=decision_record.decision_id,
                    risk_accepted=evaluation.accepted,
                    reasons=evaluation.reasons,
                )

            if not evaluation.actionable:
                await self._notifier.send_trade_update(
                    f"{decision_record.symbol} decision {decision_record.decision_id} accepted with no executable trade",
                    delivery_key=f"trade-update:{decision_record.decision_id}",
                    decision_id=decision_record.decision_id,
                )
                return DecisionLifecycleResult(
                    decision_id=decision_record.decision_id,
                    risk_accepted=evaluation.accepted,
                    reasons=evaluation.reasons,
                )

            open_request = self._paper_executor.build_open_request(
                decision_id=decision_record.decision_id,
                candidate=candidate,
                equity=risk_context.equity,
                approved_leverage=evaluation.approved_leverage or 1,
            )
            await self._notifier.send_accepted_signal(decision_record)
            position = self._paper_executor.open_position(session, open_request)
            await self._notifier.send_position_opened(position)
            return DecisionLifecycleResult(
                decision_id=decision_record.decision_id,
                risk_accepted=True,
                position_id=position.position_id,
            )
        finally:
            self._supervisor.release_symbol_decision_lock(decision_lock)
