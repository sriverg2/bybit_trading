# Review Checklist

Review changes against the following criteria:

## Architecture
- Does the change preserve modular service boundaries?
- Does it keep LLM logic separate from deterministic risk logic?
- Does it avoid introducing tight coupling?

## Safety
- Does any path bypass risk validation?
- Does any path introduce real trading behavior?
- Does any path execute model-generated code?
- Are secrets protected?

## LLM correctness
- Are prompts externalized appropriately?
- Is strict JSON enforced?
- Are parse failures handled safely?
- Are provider/model/cost details logged?

## Cost control
- Are token and cost metrics persisted?
- Are thresholds respected?
- Is fallback behavior implemented correctly?

## Paper trading logic
- Are entries/exits consistent?
- Is PnL correct?
- Are SL/TP conditions deterministic and testable?

## Observability
- Are logs structured?
- Are metrics exposed?
- Are important failures visible?

## Code quality
- Is the code maintainable?
- Is error handling reasonable?
- Are tests sufficient?