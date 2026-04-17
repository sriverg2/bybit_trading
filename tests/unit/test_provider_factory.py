from __future__ import annotations

import pytest

from app.providers import OpenAIProvider, OpenRouterProvider, build_llm_provider


@pytest.mark.asyncio
async def test_build_llm_provider_selects_openai(test_settings) -> None:
    provider = build_llm_provider(test_settings)
    try:
        assert isinstance(provider, OpenAIProvider)
    finally:
        await provider.aclose()


@pytest.mark.asyncio
async def test_build_llm_provider_selects_openrouter(test_settings) -> None:
    test_settings.runtime.llm.primary_provider = "openrouter"
    provider = build_llm_provider(test_settings)
    try:
        assert isinstance(provider, OpenRouterProvider)
    finally:
        await provider.aclose()


def test_build_llm_provider_rejects_unknown_provider(test_settings) -> None:
    test_settings.runtime.llm.primary_provider = "unknown"

    with pytest.raises(ValueError, match="Unsupported llm.primary_provider"):
        build_llm_provider(test_settings)
