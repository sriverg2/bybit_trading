"""Concrete OpenRouter chat completions client."""

from __future__ import annotations

from collections.abc import Mapping

import httpx

from app.core.config import ModelPricingConfig, OpenRouterProviderConfig
from app.providers.errors import LLMProviderError
from app.providers.http_base import HTTPProviderBase
from app.schemas.cost import ProviderCreditBalance
from app.schemas.llm import LLMProviderRequest, LLMProviderResponse


class OpenRouterProvider(HTTPProviderBase):
    """OpenRouter transport that normalizes chat completion payloads."""

    def __init__(
        self,
        *,
        api_key: str,
        config: OpenRouterProviderConfig,
        pricing_by_model: Mapping[str, ModelPricingConfig] | None = None,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        super().__init__(
            provider_name="openrouter",
            api_key=api_key,
            config=config,
            pricing_by_model=pricing_by_model,
            http_client=http_client,
        )
        self._app_name = config.app_name
        self._site_url = config.site_url

    async def generate_json(self, request: LLMProviderRequest) -> LLMProviderResponse:
        payload: dict[str, object] = {
            "model": request.model,
            "messages": [
                {"role": "system", "content": request.system_prompt},
                {"role": "user", "content": request.user_prompt},
            ],
            "max_tokens": request.max_output_tokens,
            "response_format": self._build_response_format(request),
        }
        headers = self._request_headers()

        raw_response, latency_ms = await self._post_json(
            path="/chat/completions",
            headers=headers,
            payload=payload,
            model=request.model,
        )
        content, finish_reason = self._extract_choice(raw_response, model=request.model, latency_ms=latency_ms)
        raw_usage = raw_response.get("usage")
        usage_mapping = raw_usage if isinstance(raw_usage, Mapping) else None
        usage = self._build_usage(
            model=str(raw_response.get("model") or request.model),
            raw_usage=usage_mapping,
            prompt_tokens=self._coerce_int(usage_mapping.get("prompt_tokens")) if usage_mapping else None,
            completion_tokens=self._coerce_int(usage_mapping.get("completion_tokens")) if usage_mapping else None,
            provider_cost_usd=self._coerce_float(usage_mapping.get("cost")) if usage_mapping else None,
            latency_ms=latency_ms,
        )
        return LLMProviderResponse(
            provider="openrouter",
            model=str(raw_response.get("model") or request.model),
            content=content,
            usage=usage,
            response_id=str(raw_response.get("id")) if raw_response.get("id") is not None else None,
            finish_reason=finish_reason,
            raw_response=raw_response,
        )

    async def fetch_credits(self) -> ProviderCreditBalance:
        """Fetch the latest OpenRouter credits balance."""

        raw_response, latency_ms = await self._get_json(
            path="/credits",
            headers=self._request_headers(),
            model="credits",
        )
        data = raw_response.get("data")
        if not isinstance(data, Mapping):
            raise LLMProviderError(
                provider="openrouter",
                model="credits",
                message="openrouter credits response did not include data",
                retryable=False,
                error_code="missing_credits_data",
                raw_error={"response": dict(raw_response)},
                latency_ms=latency_ms,
            )

        total_credits_usd = self._coerce_float(data.get("total_credits"))
        total_usage_usd = self._coerce_float(data.get("total_usage"))
        if total_credits_usd is None or total_usage_usd is None:
            raise LLMProviderError(
                provider="openrouter",
                model="credits",
                message="openrouter credits response did not include numeric totals",
                retryable=False,
                error_code="invalid_credits_shape",
                raw_error={"response": dict(raw_response)},
                latency_ms=latency_ms,
            )

        return ProviderCreditBalance(
            provider="openrouter",
            total_credits_usd=total_credits_usd,
            total_usage_usd=total_usage_usd,
            remaining_credits_usd=max(0.0, total_credits_usd - total_usage_usd),
            latency_ms=latency_ms,
            raw_payload=raw_response,
        )

    def _request_headers(self) -> dict[str, str]:
        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
            "X-Title": self._app_name,
        }
        if self._site_url:
            headers["HTTP-Referer"] = self._site_url
        return headers

    @staticmethod
    def _build_response_format(request: LLMProviderRequest) -> dict[str, object]:
        if request.json_schema:
            return {
                "type": "json_schema",
                "json_schema": {
                    "name": request.schema_name or "structured_response",
                    "strict": True,
                    "schema": request.json_schema,
                },
            }
        return {"type": "json_object"}

    def _extract_choice(
        self,
        raw_response: Mapping[str, object],
        *,
        model: str,
        latency_ms: int,
    ) -> tuple[str, str | None]:
        choices = raw_response.get("choices")
        if not isinstance(choices, list) or not choices:
            raise LLMProviderError(
                provider="openrouter",
                model=model,
                message="openrouter response did not include choices",
                retryable=False,
                error_code="missing_choices",
                raw_error={"response": dict(raw_response)},
                latency_ms=latency_ms,
            )

        choice = choices[0]
        if not isinstance(choice, Mapping):
            raise LLMProviderError(
                provider="openrouter",
                model=model,
                message="openrouter returned an invalid choice shape",
                retryable=False,
                error_code="invalid_choice",
                raw_error={"response": dict(raw_response)},
                latency_ms=latency_ms,
            )

        message = choice.get("message")
        finish_reason = str(choice.get("finish_reason")) if choice.get("finish_reason") is not None else None
        if not isinstance(message, Mapping):
            raise LLMProviderError(
                provider="openrouter",
                model=model,
                message="openrouter response did not include a message",
                retryable=False,
                error_code="missing_message",
                raw_error={"response": dict(raw_response)},
                latency_ms=latency_ms,
            )

        content = message.get("content")
        if isinstance(content, str) and content.strip():
            return content, finish_reason
        if isinstance(content, list):
            text_parts = [str(item.get("text")) for item in content if isinstance(item, Mapping) and item.get("text") is not None]
            if text_parts:
                return "".join(text_parts), finish_reason

        raise LLMProviderError(
            provider="openrouter",
            model=model,
            message="openrouter returned no text content",
            retryable=False,
            error_code="empty_output",
            raw_error={"response": dict(raw_response)},
            latency_ms=latency_ms,
        )
