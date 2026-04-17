from __future__ import annotations

import pytest

from app.schemas.decision import DecisionCandidate


def test_decision_candidate_parses_valid_json() -> None:
    payload = """
    {
      "symbol": "BTCUSDT",
      "regime": "trend_up",
      "strategy": "trend_breakout",
      "action": "enter_long",
      "confidence": 0.78,
      "entry_zone": [64000, 64100],
      "stop_loss": 63650,
      "take_profit": 64950,
      "requested_leverage": 2,
      "reason_summary": "Breakout continuation with room to target."
    }
    """
    candidate = DecisionCandidate.model_validate_json(payload)
    assert candidate.symbol == "BTCUSDT"
    assert candidate.entry_midpoint == 64050


def test_decision_candidate_rejects_invalid_no_trade_shape() -> None:
    payload = """
    {
      "symbol": "BTCUSDT",
      "regime": "unclear",
      "strategy": "trend_breakout",
      "action": "no_trade",
      "confidence": 0.2,
      "entry_zone": [1, 1],
      "stop_loss": 0.5,
      "take_profit": 1.5,
      "requested_leverage": 1,
      "reason_summary": "Unclear structure."
    }
    """
    with pytest.raises(ValueError):
        DecisionCandidate.model_validate_json(payload)

