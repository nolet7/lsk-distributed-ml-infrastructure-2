"""AWS Bedrock adapter.

The adapter never provisions cloud resources. Local/CI runs keep Bedrock disabled
and rely on automatic failover to the mock provider.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

from services.llm_gateway.providers.base import LLMProvider, ProviderError, ProviderResult


class BedrockProvider(LLMProvider):
    name = "bedrock"

    def __init__(self, enabled: bool, region: str) -> None:
        self.enabled = enabled
        self.region = region

    async def complete(
        self,
        *,
        model: str,
        messages: list[dict[str, Any]],
        temperature: float,
        max_tokens: int,
        tools: list[dict[str, Any]] | None = None,
    ) -> ProviderResult:
        del model, messages, temperature, max_tokens, tools
        if not self.enabled:
            raise ProviderError(
                "Bedrock is disabled for local/CI. Set GCP_BEDROCK_ENABLED=true only with "
                "existing credentials; this control plane never provisions cloud resources."
            )
        raise ProviderError(
            "Bedrock runtime invocation requires operator-supplied AWS credentials in the "
            f"environment for region {self.region}; automatic provisioning is disabled."
        )

    async def stream(self, **kwargs: Any) -> AsyncIterator[str]:
        await self.complete(**kwargs)
        yield ""  # pragma: no cover
