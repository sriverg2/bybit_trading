# Codex Bootstrap Prompt

You are implementing a production-structured Python MVP for a Bybit perpetual futures paper trading system with LLM-assisted decision making.

Read these files first:
- README.md
- AGENTS.md
- docs/product_brief.md
- docs/architecture.md
- docs/runtime_guardrails.md
- docs/risk_policy.md
- docs/cost_policy.md
- docs/development_rules.md

## Main goal
Build a safe, modular MVP that:
- ingests real-time Bybit market data
- computes market features
- uses an LLM to produce strict JSON trade decisions
- validates every decision using deterministic risk rules
- opens and tracks virtual positions only
- sends Telegram notifications
- logs token usage and costs for OpenAI/OpenRouter
- supports pause/resume/emergency stop

## Hard constraints
- paper trading only
- no real order placement
- no self-modifying code
- no shell/code execution from model outputs
- no bypass of risk_guard
- no secrets in prompts or logs

## Required services
- market_collector
- feature_engine
- decision_engine
- risk_guard
- paper_executor
- telegram_notifier
- supervisor
- cost_monitor

## Initial symbols
- BTCUSDT
- ETHUSDT
- SOLUSDT
- XRPUSDT
- DOGEUSDT

## Timeframes
- 1h regime
- 15m decision
- 5m entry refinement

## Strategies
- trend_breakout
- trend_pullback
- range_reversion
- no_trade

## Technical requirements
- Python 3.12
- FastAPI
- PostgreSQL
- Redis
- SQLAlchemy + Alembic
- Pydantic
- Docker Compose
- structured logging
- Prometheus metrics

## Deliverables
1. repository structure
2. config system
3. DB models and migrations
4. service skeletons
5. health endpoints
6. LLM provider abstraction
7. strict JSON schema parsing
8. risk validation layer
9. paper trade lifecycle
10. Telegram notifier
11. token/cost tracking
12. unit and integration tests
13. `.env.example`
14. `config/config.example.yaml`

## Implementation preferences
- clear architecture over premature optimization
- explicit schemas over loose dicts
- deterministic behavior over cleverness
- smaller safe increments over broad speculative features

When done, summarize:
- files created/changed
- architectural decisions
- tests added
- gaps / next recommended step