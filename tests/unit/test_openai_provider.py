from __future__ import annotations

import math

import httpx
import pytest

from app.core.config import HTTPProviderConfig, ModelPricingConfig
from app.providers.errors import LLMProviderError
from app.providers.openai import OpenAIProvider
from app.schemas.llm import AccountingSource, LLMProviderRequest


def _request() -> LLMProviderRequest:
    return LLMProviderRequest(
        provider="openai",
        model="gpt-4.1-mini",
        purpose="trade_decision",
        system_prompt="You are a strict JSON generator.",
        user_prompt="Return a trade decision.",
        max_input_tokens=500,
        max_output_tokens=200,
        json_schema={"type": "object", "properties": {"symbol": {"type": "string"}}, "required": ["symbol"]},
        schema_name="TradeDecision",
    )


@pytest.mark.asyncio
async def test_openai_provider_normalizes_response_and_estimates_cost() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["authorization"] == "Bearer test-key"
        payload = request.read().decode("utf-8")
        assert "json_schema" in payload
        return httpx.Response(
            200,
            json={
                "id": "resp_123",
                "model": "gpt-4.1-mini",
                "status": "completed",
                "output": [
                    {
                        "type": "message",
                        "role": "assistant",
                        "content": [{"type": "output_text", "text": '{"symbol":"BTCUSDT"}'}],
                    }
                ],
                "usage": {"input_tokens": 120, "output_tokens": 40, "total_tokens": 160},
            },
        )

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler),
        base_url="https://api.openai.com/v1",
    ) as client:
        provider = OpenAIProvider(
            api_key="test-key",
            config=HTTPProviderConfig(api_base_url="https://api.openai.com/v1", max_retries=0),
            pricing_by_model={
                "gpt-4.1-mini": ModelPricingConfig(
                    prompt_cost_per_million_usd=0.40,
                    completion_cost_per_million_usd=1.60,
                )
            },
            http_client=client,
        )
        response = await provider.generate_json(_request())

    assert response.content == '{"symbol":"BTCUSDT"}'
    assert response.response_id == "resp_123"
    assert response.usage.prompt_tokens == 120
    assert response.usage.prompt_tokens_source == AccountingSource.PROVIDER
    assert response.usage.completion_tokens == 40
    assert response.usage.completion_tokens_source == AccountingSource.PROVIDER
    assert response.usage.total_cost_source == AccountingSource.ESTIMATED
    assert math.isclose(response.usage.total_cost_usd, (120 * 0.40 + 40 * 1.60) / 1_000_000)


@pytest.mark.asyncio
async def test_openai_provider_raises_structured_error_for_rate_limits() -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            429,
            json={"error": {"message": "rate limit exceeded", "code": "rate_limit_exceeded"}},
        )

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler),
        base_url="https://api.openai.com/v1",
    ) as client:
        provider = OpenAIProvider(
            api_key="test-key",
            config=HTTPProviderConfig(api_base_url="https://api.openai.com/v1", max_retries=0),
            http_client=client,
        )
        with pytest.raises(LLMProviderError) as exc_info:
            await provider.generate_json(_request())

    assert exc_info.value.provider == "openai"
    assert exc_info.value.status_code == 429
    assert exc_info.value.retryable is True
    assert exc_info.value.error_code == "rate_limit_exceeded"
