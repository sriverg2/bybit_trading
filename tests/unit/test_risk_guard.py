from __future__ import annotations

from app.core.config import RiskConfig
from app.schemas.decision import Action, DecisionCandidate, Regime, Strategy
from app.schemas.risk import RiskContext
from app.services.risk_guard import RiskGuardService


def test_risk_guard_accepts_supported_trade() -> None:
    candidate = DecisionCandidate(
        symbol="BTCUSDT",
        regime=Regime.TREND_UP,
        strategy=Strategy.TREND_BREAKOUT,
        action=Action.ENTER_LONG,
        confidence=0.8,
        entry_zone=(100.0, 101.0),
        stop_loss=98.0,
        take_profit=105.0,
        requested_leverage=2,
        reason_summary="Trend continuation.",
    )
    service = RiskGuardService(RiskConfig(), ["BTCUSDT"])
    result = service.evaluate(candidate, RiskContext(equity=10_000, allowed_symbols=["BTCUSDT"]))
    assert result.accepted is True
    assert result.approved_leverage == 2


def test_risk_guard_rejects_limit_breach() -> None:
    candidate = DecisionCandidate(
        symbol="BTCUSDT",
        regime=Regime.RANGE,
        strategy=Strategy.RANGE_REVERSION,
        action=Action.ENTER_LONG,
        confidence=0.4,
        entry_zone=(100.0, 101.0),
        stop_loss=95.0,
        take_profit=103.0,
        requested_leverage=5,
        reason_summary="Oversized trade.",
    )
    service = RiskGuardService(RiskConfig(), ["BTCUSDT"])
    result = service.evaluate(
        candidate,
        RiskContext(
            equity=10_000,
            daily_realized_pnl=-200.0,
            open_positions=3,
            open_positions_for_symbol=1,
            allowed_symbols=["BTCUSDT"],
        ),
    )
    assert result.accepted is False
    assert "confidence below threshold" in result.reasons
    assert "requested leverage exceeds configured max" in result.reasons

