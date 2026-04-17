# Opus Review Prompt

You are reviewing code for a Python MVP of a Bybit perpetual paper trading system with LLM-assisted decision making.

Read these first:
- README.md
- AGENTS.md
- docs/runtime_guardrails.md
- docs/risk_policy.md
- docs/cost_policy.md
- docs/review_checklist.md

Then review the changed files.

Your task:
1. Identify architectural issues
2. Identify safety issues
3. Identify correctness issues
4. Identify cost-monitoring gaps
5. Identify test coverage gaps
6. Suggest concrete improvements

Important context:
- MVP is paper trading only
- LLM is advisory only
- risk validation must be deterministic
- no real order placement
- no self-modifying code
- all LLM usage must be cost-tracked

Return your review in this structure:

## Critical issues
- ...

## Important issues
- ...

## Nice-to-have improvements
- ...

## Missing tests
- ...

## Suggested refactors
- ...

## Final verdict
- approve / approve with changes / needs rework