# Bybit LLM Paper Trader

A production-structured Python MVP for LLM-assisted paper trading on Bybit perpetual futures.

## Goal
Build a safe, modular paper trading system that:
- consumes live Bybit market data
- computes deterministic market features
- uses an LLM to produce structured trade decisions
- validates every decision through deterministic risk rules
- tracks virtual trades and outcomes
- sends Telegram notifications
- monitors token usage and API costs for OpenAI/OpenRouter

## MVP scope
Included:
- Bybit perpetual market data ingestion
- multi-timeframe decision flow (1h / 15m / 5m)
- paper trading only
- Telegram notifications
- strict JSON LLM outputs
- risk validation
- virtual trade lifecycle tracking
- cost/token accounting
- supervisor controls (pause/resume/emergency stop)

Excluded:
- real order placement
- live trading
- self-modifying code
- unrestricted shell access for LLMs
- multi-exchange support

## Initial symbols
- BTCUSDT
- ETHUSDT
- SOLUSDT
- XRPUSDT
- DOGEUSDT

## Strategies
- trend_breakout
- trend_pullback
- range_reversion
- no_trade

## Architecture documents
- `AGENTS.md` — rules for coding agents
- `docs/product_brief.md`
- `docs/architecture.md`
- `docs/runtime_guardrails.md`
- `docs/risk_policy.md`
- `docs/cost_policy.md`
- `docs/development_rules.md`
- `docs/review_checklist.md`

## Main services
- market_collector
- feature_engine
- decision_engine
- risk_guard
- paper_executor
- telegram_notifier
- supervisor
- cost_monitor
- orchestrator

## Principles
1. LLM is advisory, not sovereign.
2. Deterministic validation always overrides model output.
3. No real trading in MVP.
4. Every LLM request must be logged with usage and estimated cost.
5. Runtime safety is more important than signal frequency.

## Local development
1. Copy `.env.example` to `.env`
2. Copy `config/config.example.yaml` to `config/config.yaml`
3. Create a virtualenv and install dependencies with `pip install -e '.[dev]'`
4. Start dependencies with Docker Compose
5. Run migrations with `alembic upgrade head`
6. Start the API with `uvicorn app.main:app --reload`

## Scaffold status
The repository now includes:
- FastAPI app and health/metrics endpoints
- SQLAlchemy models and Alembic migration
- YAML + environment configuration loading
- Bybit V5 public market collector with normalized ticker/candle snapshots
- Redis-backed runtime state for supervisor controls, freshness markers, and short-lived symbol coordination
- centralized runtime orchestrator for snapshot cadence, 15m decision boundaries, daily summaries, and cost checks
- LLM provider abstraction with concrete OpenAI/OpenRouter clients plus a mock provider
- deterministic risk guard and paper executor
- Telegram notifier delivery with retries plus richer supervisor controls and alert transitions
- unit and integration tests for core flows

## Testing
Run unit and integration tests before merging major changes:

```bash
.venv/bin/python -m pytest
```

## Notes for agents
Read `AGENTS.md` before making code changes.
