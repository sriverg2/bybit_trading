"""Deterministic paper trade sizing and lifecycle management."""

from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from app.core.config import RiskConfig
from app.core.metrics import OPEN_POSITIONS_GAUGE
from app.db.base import utc_now
from app.db.models.paper import PaperPosition, PaperTradeEvent
from app.schemas.decision import Action, DecisionCandidate
from app.schemas.paper import PositionCloseRequest, PositionOpenRequest, PositionSide, PositionSnapshot, PositionStatus


class PaperExecutorService:
    """Open and close virtual positions after deterministic validation."""

    def __init__(self, config: RiskConfig) -> None:
        self._config = config

    def build_open_request(
        self,
        decision_id: str,
        candidate: DecisionCandidate,
        equity: float,
        approved_leverage: int,
    ) -> PositionOpenRequest:
        """Convert a validated decision into a deterministic position size."""

        entry_price = candidate.entry_midpoint
        risk_amount = equity * (self._config.max_risk_per_trade_pct / 100)
        price_risk = abs(entry_price - candidate.stop_loss)
        if price_risk <= 0:
            raise ValueError("price risk must be positive")

        initial_quantity = risk_amount / price_risk
        max_notional = equity * approved_leverage
        notional = min(initial_quantity * entry_price, max_notional)
        quantity = notional / entry_price
        side = PositionSide.LONG if candidate.action == Action.ENTER_LONG else PositionSide.SHORT

        return PositionOpenRequest(
            decision_id=decision_id,
            symbol=candidate.symbol,
            side=side,
            entry_price=entry_price,
            stop_loss=candidate.stop_loss,
            take_profit=candidate.take_profit,
            leverage=approved_leverage,
            quantity=round(quantity, 8),
            notional=round(notional, 8),
        )

    def open_position(self, session: Session, request: PositionOpenRequest) -> PaperPosition:
        """Persist a new paper position and open event."""

        position = PaperPosition(
            decision_id=request.decision_id,
            symbol=request.symbol,
            side=request.side.value,
            status=PositionStatus.OPEN.value,
            entry_price=request.entry_price,
            stop_loss=request.stop_loss,
            take_profit=request.take_profit,
            leverage=request.leverage,
            quantity=request.quantity,
            notional=request.notional,
        )
        session.add(position)
        session.flush()
        event = PaperTradeEvent(
            position_id=position.position_id,
            event_type="opened",
            event_payload={"entry_price": request.entry_price, "quantity": request.quantity},
        )
        session.add(event)
        session.commit()
        OPEN_POSITIONS_GAUGE.inc()
        session.refresh(position)
        return position

    def close_position(self, session: Session, position: PaperPosition, request: PositionCloseRequest) -> PaperPosition:
        """Close an existing paper position."""

        position.exit_price = request.exit_price
        position.realized_pnl = self.calculate_realized_pnl(
            side=PositionSide(position.side),
            entry_price=position.entry_price,
            exit_price=request.exit_price,
            quantity=position.quantity,
        )
        position.status = PositionStatus.CLOSED.value
        position.closed_at = utc_now()
        event = PaperTradeEvent(
            position_id=position.position_id,
            event_type="closed",
            event_payload={"exit_price": request.exit_price, "reason": request.reason, "realized_pnl": position.realized_pnl},
        )
        session.add(event)
        session.commit()
        OPEN_POSITIONS_GAUGE.dec()
        session.refresh(position)
        return position

    def snapshot(self, position: PaperPosition) -> PositionSnapshot:
        """Serialize a position."""

        return PositionSnapshot(
            position_id=position.position_id,
            decision_id=position.decision_id,
            symbol=position.symbol,
            side=PositionSide(position.side),
            status=PositionStatus(position.status),
            entry_price=position.entry_price,
            stop_loss=position.stop_loss,
            take_profit=position.take_profit,
            leverage=position.leverage,
            quantity=position.quantity,
            notional=position.notional,
            realized_pnl=position.realized_pnl,
            opened_at=position.opened_at,
            closed_at=position.closed_at,
        )

    @staticmethod
    def calculate_realized_pnl(*, side: PositionSide, entry_price: float, exit_price: float, quantity: float) -> float:
        """Return realized PnL for a closed position."""

        if side == PositionSide.LONG:
            return round((exit_price - entry_price) * quantity, 8)
        return round((entry_price - exit_price) * quantity, 8)

    @staticmethod
    def calculate_unrealized_pnl(*, side: PositionSide, entry_price: float, mark_price: float, quantity: float) -> float:
        """Return unrealized PnL for an open position."""

        if side == PositionSide.LONG:
            return round((mark_price - entry_price) * quantity, 8)
        return round((entry_price - mark_price) * quantity, 8)

