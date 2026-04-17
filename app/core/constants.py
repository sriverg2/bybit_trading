"""Project-wide constants and allowed values."""

from __future__ import annotations

DEFAULT_SYMBOLS: tuple[str, ...] = ("BTCUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT", "DOGEUSDT")
ALLOWED_STRATEGIES: tuple[str, ...] = (
    "trend_breakout",
    "trend_pullback",
    "range_reversion",
    "no_trade",
)
ALLOWED_ACTIONS: tuple[str, ...] = ("enter_long", "enter_short", "no_trade")
ALLOWED_REGIMES: tuple[str, ...] = ("trend_up", "trend_down", "range", "high_volatility", "unclear")
RUNTIME_CONTROL_KEY = "global"

