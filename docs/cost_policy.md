# Cost Policy

## Goal
Track and control LLM token usage and spend for OpenAI and OpenRouter.

## Required per-request fields
- provider
- model
- request purpose
- input tokens
- output tokens
- estimated or returned cost
- token and cost source metadata
- latency
- timestamp

## Accounting notes
- OpenRouter cost and token usage should be captured from provider responses when available.
- OpenAI token usage should be captured from provider responses when available.
- OpenAI cost should be estimated from configured model pricing when explicit provider cost is unavailable.
- If token or cost data cannot be obtained exactly, store partial accounting and mark the source explicitly as provider, estimated, or unavailable.
- Request-level accounting must be persisted in application tables even when provider polling fails or provider-side dashboards are unavailable.
- Daily and monthly rollups must be materialized by provider, model, and request purpose.
- Rollups should preserve uncertainty by separating provider-reported cost, estimated cost, and request counts where cost is unavailable.

## Credits monitoring
- OpenRouter credits should be polled from the provider API on the recurring cost-monitor cycle when configured.
- Each poll result should be stored as an application snapshot, including failed polls.
- Remaining credits should be derived as total credits minus total usage.
- Low remaining OpenRouter credits should trigger alerts and fallback recommendations.

## Budget limits
Configurable:
- OPENAI_DAILY_BUDGET_USD
- OPENAI_MONTHLY_BUDGET_USD
- OPENROUTER_DAILY_BUDGET_USD
- OPENROUTER_MONTHLY_BUDGET_USD
- OPENROUTER_LOW_CREDITS_THRESHOLD_USD
- MAX_COST_PER_DECISION_USD
- MAX_INPUT_TOKENS_PER_REQUEST
- MAX_OUTPUT_TOKENS_PER_REQUEST

## Degradation policy
When thresholds are approached or exceeded:
1. warn via Telegram
2. switch to fallback model
3. reduce decision frequency
4. suspend new decision calls if necessary

Primary-model policy should remain deterministic:
- `warn`: continue on the primary model and alert
- `degrade`: recommend fallback and mark the runtime degraded
- `suspend`: stop new decisions on the primary model until the condition clears

## Reporting
Daily summary must include:
- requests by provider/model
- input/output tokens
- total cost
- threshold breaches
