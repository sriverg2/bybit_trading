from __future__ import annotations

import httpx
import pytest

from app.core.config import OpenRouterProviderConfig
from app.providers.errors import LLMProviderError
from app.providers.openrouter import OpenRouterProvider
from app.schemas.llm import AccountingSource, LLMProviderRequest


def _request() -> LLMProviderRequest:
    return LLMProviderRequest(
        provider="openrouter",
        model="openai/gpt-4.1-mini",
        purpose="trade_decision",
        system_prompt="You are a strict JSON generator.",
        user_prompt="Return a trade decision.",
        max_input_tokens=500,
        max_output_tokens=200,
        json_schema={"type": "object", "properties": {"symbol": {"type": "string"}}, "required": ["symbol"]},
        schema_name="TradeDecision",
    )


@pytest.mark.asyncio
async def test_openrouter_provider_normalizes_response_and_uses_reported_cost() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["authorization"] == "Bearer test-key"
        assert request.headers["x-title"] == "Bybit Test"
        assert request.headers["http-referer"] == "https://example.test"
        return httpx.Response(
            200,
            json={
                "id": "gen_123",
                "model": "openai/gpt-4.1-mini",
                "choices": [
                    {
                        "message": {"role": "assistant", "content": '{"symbol":"BTCUSDT"}'},
                        "finish_reason": "stop",
                    }
                ],
                "usage": {
                    "prompt_tokens": 200,
                    "completion_tokens": 60,
                    "total_tokens": 260,
                    "cost": 0.00052,
                },
            },
        )

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler),
        base_url="https://openrouter.ai/api/v1",
    ) as client:
        provider = OpenRouterProvider(
            api_key="test-key",
            config=OpenRouterProviderConfig(
                api_base_url="https://openrouter.ai/api/v1",
                max_retries=0,
                app_name="Bybit Test",
                site_url="https://example.test",
            ),
            http_client=client,
        )
        response = await provider.generate_json(_request())

    assert response.content == '{"symbol":"BTCUSDT"}'
    assert response.finish_reason == "stop"
    assert response.usage.prompt_tokens == 200
    assert response.usage.completion_tokens == 60
    assert response.usage.total_cost_usd == 0.00052
    assert response.usage.total_cost_source == AccountingSource.PROVIDER


@pytest.mark.asyncio
async def test_openrouter_provider_fetches_credit_balance() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/v1/credits"
        assert request.headers["authorization"] == "Bearer test-key"
        return httpx.Response(
            200,
            json={
                "data": {
                    "total_credits": 25.0,
                    "total_usage": 7.5,
                }
            },
        )

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler),
        base_url="https://openrouter.ai/api/v1",
    ) as client:
        provider = OpenRouterProvider(
            api_key="test-key",
            config=OpenRouterProviderConfig(api_base_url="https://openrouter.ai/api/v1", max_retries=0),
            http_client=client,
        )
        balance = await provider.fetch_credits()

    assert balance.provider == "openrouter"
    assert balance.total_credits_usd == 25.0
    assert balance.total_usage_usd == 7.5
    assert balance.remaining_credits_usd == 17.5


@pytest.mark.asyncio
async def test_openrouter_provider_raises_structured_timeout_errors() -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out")

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler),
        base_url="https://openrouter.ai/api/v1",
    ) as client:
        provider = OpenRouterProvider(
            api_key="test-key",
            config=OpenRouterProviderConfig(api_base_url="https://openrouter.ai/api/v1", max_retries=0),
            http_client=client,
        )
        with pytest.raises(LLMProviderError) as exc_info:
            await provider.generate_json(_request())

    assert exc_info.value.provider == "openrouter"
    assert exc_info.value.retryable is True
    assert exc_info.value.error_code == "timeout"
