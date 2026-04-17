"""LLM provider abstraction."""

from __future__ import annotations

from typing import Protocol

from app.schemas.llm import LLMProviderRequest, LLMProviderResponse


class LLMProvider(Protocol):
    """Interface for provider-specific LLM implementations."""

    async def generate_json(self, request: LLMProviderRequest) -> LLMProviderResponse:
        """Generate strict JSON for a structured prompt."""

