"""Shared helpers for HTTP-backed LLM providers."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Mapping

import httpx

from app.core.config import HTTPProviderConfig, ModelPricingConfig
from app.providers.errors import LLMProviderError
from app.schemas.llm import AccountingSource, LLMUsage

RETRYABLE_STATUS_CODES = frozenset({408, 409, 429, 500, 502, 503, 504})


class ModelCostEstimator:
    """Estimate request cost when a provider does not return one directly."""

    def __init__(self, pricing_by_model: Mapping[str, ModelPricingConfig] | None = None) -> None:
        self._pricing_by_model = dict(pricing_by_model or {})

    def estimate(
        self,
        *,
        model: str,
        prompt_tokens: int | None,
        completion_tokens: int | None,
    ) -> tuple[float, AccountingSource]:
        if prompt_tokens is None or completion_tokens is None:
            return 0.0, AccountingSource.UNAVAILABLE

        pricing = self._pricing_by_model.get(model)
        if pricing is None:
            return 0.0, AccountingSource.UNAVAILABLE

        total = (
            prompt_tokens * pricing.prompt_cost_per_million_usd
            + completion_tokens * pricing.completion_cost_per_million_usd
        ) / 1_000_000
        return total, AccountingSource.ESTIMATED


class HTTPProviderBase:
    """Base transport with timeout, retry, and error normalization."""

    provider_name: str

    def __init__(
        self,
        *,
        provider_name: str,
        api_key: str,
        config: HTTPProviderConfig,
        pricing_by_model: Mapping[str, ModelPricingConfig] | None = None,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self.provider_name = provider_name
        self._api_key = api_key
        self._config = config
        self._cost_estimator = ModelCostEstimator(pricing_by_model)
        self._owns_client = http_client is None
        self._http = http_client or httpx.AsyncClient(base_url=config.api_base_url.rstrip("/"))

    async def aclose(self) -> None:
        """Release provider-owned network resources."""

        if self._owns_client:
            await self._http.aclose()

    async def _request_json(
        self,
        *,
        method: str,
        path: str,
        headers: Mapping[str, str],
        payload: dict[str, object] | None,
        model: str,
    ) -> tuple[dict[str, object], int]:
        started = time.perf_counter()
        last_error: LLMProviderError | None = None

        for attempt in range(self._config.max_retries + 1):
            try:
                request_kwargs: dict[str, object] = {
                    "method": method,
                    "url": path,
                    "headers": dict(headers),
                    "timeout": self._config.timeout_seconds,
                }
                if payload is not None:
                    request_kwargs["json"] = payload
                response = await self._http.request(
                    **request_kwargs,
                )
            except httpx.TimeoutException as exc:
                last_error = LLMProviderError(
                    provider=self.provider_name,
                    model=model,
                    message=f"{self.provider_name} request timed out",
                    retryable=True,
                    error_code="timeout",
                    raw_error={"error": str(exc)},
                    latency_ms=self._latency_ms(started),
                )
                if attempt < self._config.max_retries:
                    await self._sleep_before_retry(attempt)
                    continue
                raise last_error from exc
            except httpx.HTTPError as exc:
                last_error = LLMProviderError(
                    provider=self.provider_name,
                    model=model,
                    message=f"{self.provider_name} transport error",
                    retryable=True,
                    error_code="transport_error",
                    raw_error={"error": str(exc)},
                    latency_ms=self._latency_ms(started),
                )
                if attempt < self._config.max_retries:
                    await self._sleep_before_retry(attempt)
                    continue
                raise last_error from exc

            if response.status_code in RETRYABLE_STATUS_CODES and attempt < self._config.max_retries:
                await self._sleep_before_retry(attempt)
                continue

            if response.is_error:
                raise self._build_api_error(response=response, model=model, latency_ms=self._latency_ms(started))

            try:
                response_body = response.json()
            except ValueError as exc:
                raise LLMProviderError(
                    provider=self.provider_name,
                    model=model,
                    message=f"{self.provider_name} returned invalid JSON",
                    retryable=False,
                    error_code="invalid_response_json",
                    raw_error={"response_text": response.text},
                    latency_ms=self._latency_ms(started),
                ) from exc

            if not isinstance(response_body, dict):
                raise LLMProviderError(
                    provider=self.provider_name,
                    model=model,
                    message=f"{self.provider_name} returned an unexpected response shape",
                    retryable=False,
                    error_code="invalid_response_shape",
                    raw_error={"response_body": response_body},
                    latency_ms=self._latency_ms(started),
                )

            return response_body, self._latency_ms(started)

        if last_error is not None:
            raise last_error
        raise RuntimeError("unreachable")

    async def _post_json(
        self,
        *,
        path: str,
        headers: Mapping[str, str],
        payload: dict[str, object],
        model: str,
    ) -> tuple[dict[str, object], int]:
        return await self._request_json(
            method="POST",
            path=path,
            headers=headers,
            payload=payload,
            model=model,
        )

    async def _get_json(
        self,
        *,
        path: str,
        headers: Mapping[str, str],
        model: str,
    ) -> tuple[dict[str, object], int]:
        return await self._request_json(
            method="GET",
            path=path,
            headers=headers,
            payload=None,
            model=model,
        )

    def _build_usage(
        self,
        *,
        model: str,
        raw_usage: Mapping[str, object] | None,
        prompt_tokens: int | None,
        completion_tokens: int | None,
        provider_cost_usd: float | None,
        latency_ms: int,
    ) -> LLMUsage:
        prompt_source = AccountingSource.PROVIDER if prompt_tokens is not None else AccountingSource.UNAVAILABLE
        completion_source = AccountingSource.PROVIDER if completion_tokens is not None else AccountingSource.UNAVAILABLE

        total_cost_usd = 0.0
        total_cost_source = AccountingSource.UNAVAILABLE
        if provider_cost_usd is not None:
            total_cost_usd = provider_cost_usd
            total_cost_source = AccountingSource.PROVIDER
        else:
            estimated_cost, estimated_source = self._cost_estimator.estimate(
                model=model,
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
            )
            total_cost_usd = estimated_cost
            total_cost_source = estimated_source

        return LLMUsage(
            prompt_tokens=prompt_tokens or 0,
            prompt_tokens_source=prompt_source,
            completion_tokens=completion_tokens or 0,
            completion_tokens_source=completion_source,
            total_cost_usd=total_cost_usd,
            total_cost_source=total_cost_source,
            latency_ms=latency_ms,
            raw_usage=dict(raw_usage or {}),
        )

    def _build_api_error(self, *, response: httpx.Response, model: str, latency_ms: int) -> LLMProviderError:
        raw_error = self._parse_error_body(response)
        error_details = raw_error.get("error") if isinstance(raw_error.get("error"), dict) else raw_error
        message = "provider request failed"
        error_code: str | None = None
        if isinstance(error_details, dict):
            message = str(error_details.get("message") or error_details.get("detail") or message)
            raw_code = error_details.get("code")
            error_code = str(raw_code) if raw_code is not None else None

        return LLMProviderError(
            provider=self.provider_name,
            model=model,
            message=message,
            retryable=response.status_code in RETRYABLE_STATUS_CODES,
            status_code=response.status_code,
            error_code=error_code,
            raw_error=raw_error,
            latency_ms=latency_ms,
        )

    @staticmethod
    def _coerce_int(value: object) -> int | None:
        if value is None:
            return None
        if isinstance(value, bool):
            return int(value)
        if isinstance(value, (int, float)):
            return int(value)
        if isinstance(value, str) and value.strip():
            return int(float(value))
        return None

    @staticmethod
    def _coerce_float(value: object) -> float | None:
        if value is None:
            return None
        if isinstance(value, bool):
            return float(value)
        if isinstance(value, (int, float)):
            return float(value)
        if isinstance(value, str) and value.strip():
            return float(value)
        return None

    @staticmethod
    def _latency_ms(started: float) -> int:
        return max(0, int((time.perf_counter() - started) * 1000))

    async def _sleep_before_retry(self, attempt: int) -> None:
        await asyncio.sleep(self._config.retry_backoff_seconds * (2**attempt))

    @staticmethod
    def _parse_error_body(response: httpx.Response) -> dict[str, object]:
        try:
            payload = response.json()
        except ValueError:
            return {"status_code": response.status_code, "error": {"message": response.text}}

        if isinstance(payload, dict):
            return payload
        return {"status_code": response.status_code, "error": {"message": str(payload)}}
