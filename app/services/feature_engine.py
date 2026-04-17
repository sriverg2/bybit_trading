"""Deterministic market feature generation."""

from __future__ import annotations

import math
from datetime import datetime, timezone

from app.schemas.market import Candle, MarketSummary, TimeframeSummary


class FeatureEngineService:
    """Build normalized market summaries from candles."""

    def build_market_summary(self, symbol: str, candles_by_timeframe: dict[str, list[Candle]]) -> MarketSummary:
        """Create a structured summary for prompt input."""

        timeframe_summaries: dict[str, TimeframeSummary] = {}
        notes: list[str] = []

        for timeframe, candles in candles_by_timeframe.items():
            if len(candles) < 2:
                raise ValueError(f"{timeframe} requires at least two candles")

            first = candles[0]
            last = candles[-1]
            closes = [candle.close for candle in candles]
            volumes = [candle.volume for candle in candles]
            mean_close = sum(closes) / len(closes)
            variance = sum((value - mean_close) ** 2 for value in closes) / len(closes)
            volatility_pct = (math.sqrt(variance) / mean_close) * 100 if mean_close else 0.0
            direction = "up" if last.close > first.close else "down" if last.close < first.close else "flat"
            range_pct = ((max(candle.high for candle in candles) - min(candle.low for candle in candles)) / last.close) * 100
            change_pct = ((last.close - first.close) / first.close) * 100
            timeframe_summaries[timeframe] = TimeframeSummary(
                timeframe=timeframe,
                latest_close=last.close,
                percent_change=round(change_pct, 4),
                range_pct=round(range_pct, 4),
                realized_volatility_pct=round(volatility_pct, 4),
                average_volume=round(sum(volumes) / len(volumes), 4),
                direction=direction,
            )
            notes.append(f"{timeframe} direction={direction} change_pct={change_pct:.2f}")

        decision_timeframe = next(iter(timeframe_summaries.values()))
        volatility_bucket = "high" if decision_timeframe.realized_volatility_pct >= 2.0 else "normal"
        return MarketSummary(
            symbol=symbol,
            generated_at=datetime.now(timezone.utc),
            timeframes=timeframe_summaries,
            volatility_bucket=volatility_bucket,
            notes=notes,
        )

