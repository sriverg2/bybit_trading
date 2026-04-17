# Opus Architecture Review Prompt

Review the repository architecture for a Python MVP of a Bybit perpetual futures paper trading system with LLM-assisted decision making.

Read:
- README.md
- AGENTS.md
- docs/product_brief.md
- docs/architecture.md
- docs/runtime_guardrails.md
- docs/risk_policy.md
- docs/cost_policy.md

Evaluate:
1. service boundaries
2. coupling/cohesion
3. safety guarantees
4. cost-control design
5. extensibility toward future live trading without compromising MVP safety
6. observability quality
7. maintainability

Pay special attention to:
- whether LLM logic is too central
- whether deterministic validation is sufficiently independent
- whether cost tracking is first-class
- whether paper execution can later evolve into live execution cleanly

Respond with:
## Architectural strengths
## Architectural risks
## Safety concerns
## Cost-control concerns
## Refactor priorities
## Suggested target architecture