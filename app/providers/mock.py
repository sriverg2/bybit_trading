"""Deterministic mock provider for tests and local development."""

from __future__ import annotations

import json

from app.schemas.llm import AccountingSource, LLMProviderRequest, LLMProviderResponse, LLMUsage


class MockLLMProvider:
    """Static provider that returns predefined payloads by request purpose."""

    def __init__(self, responses: dict[str, object] | None = None) -> None:
        self._responses = responses or {}

    async def generate_json(self, request: LLMProviderRequest) -> LLMProviderResponse:
        payload = self._responses.get(
            request.purpose,
            {
                "symbol": "BTCUSDT",
                "regime": "unclear",
                "strategy": "no_trade",
                "action": "no_trade",
                "confidence": 0.0,
                "entry_zone": [1.0, 1.0],
                "stop_loss": 0.5,
                "take_profit": 1.5,
                "requested_leverage": 0,
                "reason_summary": "No configured response was provided.",
            },
        )
        if isinstance(payload, Exception):
            raise payload
        content = payload if isinstance(payload, str) else json.dumps(payload)
        usage = LLMUsage(
            prompt_tokens=min(len(request.system_prompt) + len(request.user_prompt), request.max_input_tokens),
            prompt_tokens_source=AccountingSource.ESTIMATED,
            completion_tokens=min(len(content), request.max_output_tokens),
            completion_tokens_source=AccountingSource.ESTIMATED,
            total_cost_usd=0.0,
            total_cost_source=AccountingSource.UNAVAILABLE,
            latency_ms=5,
        )
        return LLMProviderResponse(
            provider=request.provider,
            model=request.model,
            content=content,
            usage=usage,
            raw_response={"content": content, "mock": True},
        )
