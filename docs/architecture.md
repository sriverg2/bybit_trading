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
9. orchestrator owns recurring cadence coordination for snapshots, decisions, summaries, and cost checks

## Service responsibilities
### market_collector
Handles Bybit V5 public market ingestion, REST bootstrap for recent candles, websocket reconnects, heartbeat/stale detection, and normalized snapshot exposure for downstream services.

### feature_engine
Builds deterministic market summaries and indicators.

### decision_engine
Builds prompts, calls provider clients, parses responses, logs request-level usage and cost metadata, and refreshes app-level cost rollups.

### risk_guard
Applies hard validation and position/risk limits.

### paper_executor
Manages virtual entries, exits, PnL, and event history.

### telegram_notifier
Sends user-visible alerts and summaries.

### cost_monitor
Aggregates request logs into daily/monthly provider-model-purpose rollups, applies budget policies, stores OpenRouter credits snapshots, and exposes deterministic primary-model continuation/fallback recommendations.

### supervisor
Maintains runtime state and emergency controls. Manual pause/emergency-stop controls remain durable in PostgreSQL while live operational state such as degraded reasons, decision pause reasons, collector-running flags, freshness gates, and lightweight locks are coordinated through Redis-backed runtime state helpers rather than ad hoc cache access.

### orchestrator
Centralizes recurring runtime cadence. It evaluates market freshness on a fixed interval, aligns decision cycles to configured timeframe boundaries, emits optional daily summaries, runs periodic cost checks, and updates supervisor operational state so stale data pauses new decisions without stopping safe market collection.

## Data principles
- All trade decisions are persisted.
- All model interactions are persisted.
- Cost accounting is first-class.
- Downstream services consume normalized market snapshots rather than raw exchange payloads.
- No service may bypass risk_guard.
- PostgreSQL remains the durable system of record for historical trades, decisions, and model logs.
- Redis is reserved for ephemeral runtime coordination such as supervisor flags, service liveness hints, snapshot freshness markers, and short-lived symbol locks.
