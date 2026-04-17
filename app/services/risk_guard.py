"""Deterministic risk validation for candidate trades."""

from __future__ import annotations

from app.core.config import RiskConfig
from app.schemas.decision import Action, DecisionCandidate, Regime, Strategy
from app.schemas.risk import RiskContext, RiskEvaluation


class RiskGuardService:
    """Validate every model decision before execution."""

    def __init__(self, config: RiskConfig, allowed_symbols: list[str]) -> None:
        self._config = config
        self._allowed_symbols = allowed_symbols

    def evaluate(self, candidate: DecisionCandidate, context: RiskContext) -> RiskEvaluation:
        """Apply centralized deterministic risk rules."""

        reasons: list[str] = []
        allowed_symbols = context.allowed_symbols or self._allowed_symbols
        approved_leverage = min(candidate.requested_leverage, self._config.max_leverage)

        if candidate.symbol not in allowed_symbols:
            reasons.append("unsupported symbol")

        if candidate.confidence < self._config.min_confidence:
            reasons.append("confidence below threshold")

        if candidate.requested_leverage > self._config.max_leverage:
            reasons.append("requested leverage exceeds configured max")

        if context.open_positions >= self._config.max_open_positions:
            reasons.append("max open positions exceeded")

        if context.open_positions_for_symbol >= self._config.max_positions_per_symbol:
            reasons.append("max positions per symbol exceeded")

        daily_loss_limit = -(context.equity * self._config.max_daily_loss_pct / 100)
        if context.daily_realized_pnl <= daily_loss_limit:
            reasons.append("daily loss limit exceeded")

        if candidate.action == Action.NO_TRADE:
            return RiskEvaluation(
                accepted=not reasons,
                actionable=False,
                reasons=reasons,
                approved_leverage=0,
            )

        stop_distance_pct = abs(candidate.entry_midpoint - candidate.stop_loss) / candidate.entry_midpoint
        if stop_distance_pct < self._config.min_stop_distance_pct or stop_distance_pct > self._config.max_stop_distance_pct:
            reasons.append("stop distance outside allowed range")

        risk_reward_ratio = abs(candidate.take_profit - candidate.entry_midpoint) / abs(candidate.entry_midpoint - candidate.stop_loss)
        if risk_reward_ratio < self._config.min_risk_reward:
            reasons.append("risk reward ratio below threshold")

        if not self._strategy_matches_regime(candidate.regime, candidate.strategy):
            reasons.append("unsafe regime strategy mismatch")

        return RiskEvaluation(
            accepted=not reasons,
            actionable=not reasons and candidate.action != Action.NO_TRADE,
            reasons=reasons,
            risk_reward_ratio=round(risk_reward_ratio, 4),
            stop_distance_pct=round(stop_distance_pct, 4),
            approved_leverage=approved_leverage,
        )

    @staticmethod
    def _strategy_matches_regime(regime: Regime, strategy: Strategy) -> bool:
        if strategy == Strategy.NO_TRADE:
            return True
        if regime == Regime.RANGE:
            return strategy == Strategy.RANGE_REVERSION
        if regime in {Regime.TREND_UP, Regime.TREND_DOWN}:
            return strategy in {Strategy.TREND_BREAKOUT, Strategy.TREND_PULLBACK}
        return False

