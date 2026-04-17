"""Concrete OpenAI Responses API client."""

from __future__ import annotations

from collections.abc import Mapping

import httpx

from app.core.config import HTTPProviderConfig, ModelPricingConfig
from app.providers.errors import LLMProviderError
from app.providers.http_base import HTTPProviderBase
from app.schemas.llm import LLMProviderRequest, LLMProviderResponse


class OpenAIProvider(HTTPProviderBase):
    """OpenAI transport that normalizes Responses API payloads."""

    def __init__(
        self,
        *,
        api_key: str,
        config: HTTPProviderConfig,
        pricing_by_model: Mapping[str, ModelPricingConfig] | None = None,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        super().__init__(
            provider_name="openai",
            api_key=api_key,
            config=config,
            pricing_by_model=pricing_by_model,
            http_client=http_client,
        )

    async def generate_json(self, request: LLMProviderRequest) -> LLMProviderResponse:
        payload: dict[str, object] = {
            "model": request.model,
            "instructions": request.system_prompt,
            "input": request.user_prompt,
            "max_output_tokens": request.max_output_tokens,
            "text": {"format": self._build_text_format(request)},
        }
        raw_response, latency_ms = await self._post_json(
            path="/responses",
            headers={
                "Authorization": f"Bearer {self._api_key}",
                "Content-Type": "application/json",
            },
            payload=payload,
            model=request.model,
        )
        content = self._extract_content(raw_response, model=request.model, latency_ms=latency_ms)
        raw_usage = raw_response.get("usage")
        usage_mapping = raw_usage if isinstance(raw_usage, Mapping) else None
        usage = self._build_usage(
            model=str(raw_response.get("model") or request.model),
            raw_usage=usage_mapping,
            prompt_tokens=self._coerce_int(usage_mapping.get("input_tokens")) if usage_mapping else None,
            completion_tokens=self._coerce_int(usage_mapping.get("output_tokens")) if usage_mapping else None,
            provider_cost_usd=self._coerce_float(usage_mapping.get("cost")) if usage_mapping else None,
            latency_ms=latency_ms,
        )
        return LLMProviderResponse(
            provider="openai",
            model=str(raw_response.get("model") or request.model),
            content=content,
            usage=usage,
            response_id=str(raw_response.get("id")) if raw_response.get("id") is not None else None,
            finish_reason=self._extract_finish_reason(raw_response),
            raw_response=raw_response,
        )

    @staticmethod
    def _build_text_format(request: LLMProviderRequest) -> dict[str, object]:
        if request.json_schema:
            return {
                "type": "json_schema",
                "name": request.schema_name or "structured_response",
                "schema": request.json_schema,
                "strict": True,
            }
        return {"type": "json_object"}

    @staticmethod
    def _extract_finish_reason(raw_response: Mapping[str, object]) -> str | None:
        incomplete = raw_response.get("incomplete_details")
        if isinstance(incomplete, Mapping) and incomplete.get("reason") is not None:
            return str(incomplete.get("reason"))
        if raw_response.get("status") is not None:
            return str(raw_response.get("status"))
        return None

    def _extract_content(self, raw_response: Mapping[str, object], *, model: str, latency_ms: int) -> str:
        top_level_text = raw_response.get("output_text")
        if isinstance(top_level_text, str) and top_level_text.strip():
            return top_level_text

        output = raw_response.get("output")
        if not isinstance(output, list):
            raise LLMProviderError(
                provider="openai",
                model=model,
                message="openai response did not include output content",
                retryable=False,
                error_code="missing_output",
                raw_error={"response": dict(raw_response)},
                latency_ms=latency_ms,
            )

        text_parts: list[str] = []
        refusal_parts: list[str] = []
        for item in output:
            if not isinstance(item, Mapping):
                continue
            content = item.get("content")
            if not isinstance(content, list):
                continue
            for content_item in content:
                if not isinstance(content_item, Mapping):
                    continue
                content_type = content_item.get("type")
                if content_type == "output_text" and content_item.get("text") is not None:
                    text_parts.append(str(content_item.get("text")))
                if content_type == "refusal" and content_item.get("refusal") is not None:
                    refusal_parts.append(str(content_item.get("refusal")))

        if text_parts:
            return "".join(text_parts)

        raise LLMProviderError(
            provider="openai",
            model=model,
            message="openai returned no text output" if not refusal_parts else refusal_parts[0],
            retryable=False,
            error_code="empty_output" if not refusal_parts else "refusal",
            raw_error={"response": dict(raw_response)},
            latency_ms=latency_ms,
        )

