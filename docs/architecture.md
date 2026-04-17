# Architecture

## Core principle
The system is divided into deterministic trading components and constrained LLM advisory components.

## Flow
1. market_collector ingests Bybit market data
2. feature_engine computes normalized features
3. decision_engine calls LLM and receives strict JSON
4. risk_guard validates the candidate decision
5. paper_executor opens/closes virtual positions
6. telegram_notifier sends lifecycle updates
7. cost_monitor tracks token usage and spend
8. supervisor manages health and emergency control

## Service responsibilities
### market_collector
Handles Bybit V5 public market ingestion, REST bootstrap for recent candles, websocket reconnects, heartbeat/stale detection, and normalized snapshot exposure for downstream services.

### feature_engine
Builds deterministic market summaries and indicators.

### decision_engine
Builds prompts, calls provider clients, parses responses, logs usage and cost.

### risk_guard
Applies hard validation and position/risk limits.

### paper_executor
Manages virtual entries, exits, PnL, and event history.

### telegram_notifier
Sends user-visible alerts and summaries.

### cost_monitor
Aggregates cost/usage and applies budget policies.

### supervisor
Maintains runtime state and emergency controls.

## Data principles
- All trade decisions are persisted.
- All model interactions are persisted.
- Cost accounting is first-class.
- Downstream services consume normalized market snapshots rather than raw exchange payloads.
- No service may bypass risk_guard.
