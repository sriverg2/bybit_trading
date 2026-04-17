# Runtime Guardrails

## Primary rule
The LLM is an advisory component. It is not the final authority.

## Mandatory constraints
1. The system is paper-trading only in MVP.
2. No real orders may be placed.
3. LLM output must be strict JSON and pass schema validation.
4. Every candidate trade must pass deterministic risk validation.
5. Python risk rules override the model in all cases.
6. The model may only choose among allowed strategies/actions.
7. No runtime self-modifying code.
8. No execution of model-generated code.
9. No shell access from runtime LLM flows.
10. No secrets in prompts or model-visible logs.

## Emergency behavior
The system must be able to:
- pause decisions
- reject new signals
- keep collecting market data
- alert via Telegram
- downgrade to cheaper model or suspend decisioning if cost limits are reached
- coordinate active pause/emergency flags, freshness markers, and short-lived runtime locks through Redis-backed ephemeral state
- preserve durable decision, trade, and cost history in PostgreSQL rather than Redis
- surface explicit supervisor states: RUNNING, PAUSED, DEGRADED, EMERGENCY_STOP

## Failure handling
If any of these happen, prefer safe degradation:
- repeated parse failures
- invalid schema
- budget threshold breach
- market data stale
- Redis/runtime-state unavailable for coordination
- DB unavailable
- excessive signal churn

## Supervisor state rules
- `RUNNING`: no manual pause, no emergency stop, and no active operational degradation reasons.
- `PAUSED`: operator paused new decisions; market collection may continue.
- `DEGRADED`: safe-mode condition active such as stale market data, incomplete snapshots at a decision boundary, unhealthy collector behavior, or budget-driven decision suspension. New decisions may be paused while observability stays online.
- `EMERGENCY_STOP`: operator-triggered hard stop for new decisions. No automatic recovery should clear this state.
