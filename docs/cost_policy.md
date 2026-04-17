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
- latency
- timestamp

## Accounting notes
- OpenRouter cost and token usage should be captured from provider responses when available.
- OpenAI token usage should be captured from provider responses when available.
- OpenAI cost should be estimated from configured model pricing when explicit provider cost is unavailable.
- If token or cost data cannot be obtained exactly, store partial accounting and mark the source explicitly as provider, estimated, or unavailable.

## Budget limits
Configurable:
- OPENAI_DAILY_BUDGET_USD
- OPENAI_MONTHLY_BUDGET_USD
- OPENROUTER_DAILY_BUDGET_USD
- OPENROUTER_MONTHLY_BUDGET_USD
- MAX_COST_PER_DECISION_USD
- MAX_INPUT_TOKENS_PER_REQUEST
- MAX_OUTPUT_TOKENS_PER_REQUEST

## Degradation policy
When thresholds are approached or exceeded:
1. warn via Telegram
2. switch to fallback model
3. reduce decision frequency
4. suspend new decision calls if necessary

## Reporting
Daily summary must include:
- requests by provider/model
- input/output tokens
- total cost
- threshold breaches
