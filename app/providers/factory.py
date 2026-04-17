"""Factory for config-driven provider selection."""

from __future__ import annotations

from app.core.config import Settings
from app.providers.base import LLMProvider
from app.providers.openai import OpenAIProvider
from app.providers.openrouter import OpenRouterProvider


def build_llm_provider(settings: Settings) -> LLMProvider:
    """Instantiate the configured concrete provider."""

    provider_name = settings.runtime.llm.primary_provider.lower()
    pricing = settings.runtime.cost.model_pricing.get(provider_name, {})

    if provider_name == "openai":
        if not settings.env.openai_api_key:
            raise ValueError("OPENAI_API_KEY is required when llm.primary_provider is openai")
        return OpenAIProvider(
            api_key=settings.env.openai_api_key,
            config=settings.runtime.llm.openai,
            pricing_by_model=pricing,
        )

    if provider_name == "openrouter":
        if not settings.env.openrouter_api_key:
            raise ValueError("OPENROUTER_API_KEY is required when llm.primary_provider is openrouter")
        return OpenRouterProvider(
            api_key=settings.env.openrouter_api_key,
            config=settings.runtime.llm.openrouter,
            pricing_by_model=pricing,
        )

    raise ValueError(f"Unsupported llm.primary_provider: {settings.runtime.llm.primary_provider}")
