# Product Brief

## Objective
Create a safe MVP of an autonomous-but-constrained futures paper trading system for Bybit.

## User workflow
1. System ingests real-time Bybit market data.
2. System computes deterministic market features.
3. LLM produces structured JSON trade decisions.
4. Risk engine validates or rejects decisions.
5. Accepted signals become virtual positions.
6. The system tracks outcomes using live market data.
7. Telegram sends notifications about signals and outcomes.
8. Token usage and API spend are monitored continuously.

## MVP success criteria
- live data works reliably
- structured decisions are generated on cadence
- rejected/accepted decisions are explainable
- paper trades are tracked correctly
- Telegram notifications are clear
- token/cost monitoring is visible and actionable

## Non-goals
- live execution
- fully autonomous self-modifying strategy logic
- portfolio optimization
- multi-exchange arbitrage