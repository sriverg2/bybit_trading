# Risk Policy

## MVP mode
Paper trading only.

## Initial limits
- max open positions: 3
- max positions per symbol: 1
- max leverage: 3x
- max risk per trade: 0.25% virtual equity
- max daily loss: 1.5% virtual equity
- minimum RR: 1.8
- cooldown after loss: configurable
- no martingale
- no averaging down
- no unrestricted pyramiding

## Validation rules
Reject any signal if:
- schema invalid
- unsupported symbol
- confidence below threshold
- invalid SL/TP logic
- requested leverage exceeds configured max
- stop distance outside allowed range
- RR below threshold
- unsafe regime/strategy mismatch
- position limits exceeded
- daily loss limit exceeded

## Notes
All risk decisions must be deterministic and test-covered.