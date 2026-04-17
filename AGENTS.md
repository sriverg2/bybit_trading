# AGENTS.md

This file defines the rules for coding agents working on this repository.

## Project purpose
This repository implements a safe MVP for Bybit perpetual futures paper trading with LLM-assisted decision making.

The project is intentionally constrained:
- paper trading only
- no real order placement
- no self-modifying code
- no unrestricted autonomous behavior
- deterministic risk validation always overrides model output

## Read these first
Before making changes, read:
1. `README.md`
2. `docs/product_brief.md`
3. `docs/architecture.md`
4. `docs/runtime_guardrails.md`
5. `docs/risk_policy.md`
6. `docs/cost_policy.md`
7. `docs/development_rules.md`

## Core architecture rules
1. Keep the system modular.
2. Separate services by responsibility.
3. LLM provider logic must be abstracted behind a provider interface.
4. Runtime decision prompts must not be hardcoded inline in random files.
5. All LLM requests must be logged with:
   - provider
   - model
   - request purpose
   - input tokens
   - output tokens
   - estimated or returned cost
   - latency
6. Risk rules must remain deterministic and centralized.
7. No feature may bypass `risk_guard`.
8. No code should be added for real trading unless explicitly requested.
9. No changes should introduce direct execution of model-generated code.
10. Supervisor may pause/resume services but must not mutate code automatically.

## Allowed technologies
Prefer:
- Python 3.12
- FastAPI
- SQLAlchemy
- Alembic
- PostgreSQL
- Redis
- Pydantic
- Docker Compose
- Prometheus instrumentation
- structured logging

## Coding style
1. Use type hints everywhere practical.
2. Prefer explicit Pydantic schemas for external and internal payloads.
3. Keep files focused and not overly large.
4. Avoid hidden coupling across services.
5. Use dependency injection where useful.
6. Prefer clear, maintainable code over clever abstractions.
7. Add docstrings for public classes/functions.
8. Avoid magic constants; place them in config or named constants.

## Safety rules
1. Never add real Bybit order placement in MVP code paths.
2. Never allow LLM output to directly determine final leverage, position size, or execution without validation.
3. Never log secrets.
4. Never place secrets in prompts.
5. Never allow shell or filesystem write access from runtime LLM flows.
6. Never execute code returned by a model.

## Cost-control rules
1. Every LLM request must include usage tracking hooks.
2. Enforce per-request max token limits.
3. Enforce budget-aware fallback logic.
4. Preserve provider/model metadata in DB records.
5. Add alerts for budget thresholds.

## Database rules
1. Use Alembic migrations for schema changes.
2. Do not introduce breaking schema changes without updating docs.
3. Keep models and migrations aligned.
4. Add indexes for time-series and lookup-heavy tables.

## Testing rules
When adding or changing behavior, add or update:
- unit tests for parsing / logic / validation
- integration tests for service boundaries where practical

At minimum, protect:
- schema parsing
- risk validation
- PnL calculations
- decision lifecycle
- cost accounting

## Logging and observability
1. Use structured logs.
2. Include correlation ids / decision ids where applicable.
3. Add metrics for key flows:
   - decision latency
   - parse failures
   - accepted/rejected signals
   - open positions
   - token usage
   - cost usage
4. Do not emit noisy logs on every internal micro-step unless helpful.

## Change discipline
When implementing a feature:
1. update or confirm schemas
2. implement service logic
3. add tests
4. update docs if architecture or behavior changed

## If requirements are ambiguous
Prefer:
- safety
- determinism
- smaller scope
- explicit config flags
- paper-trading-only behavior

Do not silently expand the scope into live trading or autonomous code modification.

## Output expectations for coding agents
When making substantial changes:
- summarize files changed
- explain architectural impact
- mention tests added/updated
- mention risks or follow-up work