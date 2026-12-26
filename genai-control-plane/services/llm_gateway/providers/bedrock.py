"""AWS Bedrock adapter using the bedrock-runtime Converse API.

The adapter never provisions cloud resources. Local/CI runs keep Bedrock disabled
unless `GCP_BEDROCK_ENABLED=true` and a client or credentials already exist.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from typing import Any

from services.llm_gateway.providers.base import LLMProvider, ProviderError, ProviderResult


def _to_bedrock_messages(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    converted: list[dict[str, Any]] = []
    for message in messages:
        role = message.get("role") or "user"
        if role == "system":
            role = "user"
        if role not in {"user", "assistant"}:
            role = "user"
        content = message.get("content") or ""
        converted.append({"role": role, "content": [{"text": str(content)}]})
    return converted or [{"role": "user", "content": [{"text": ""}]}]


class BedrockProvider(LLMProvider):
    name = "bedrock"

    def __init__(
        self,
        enabled: bool,
        region: str,
        client: Any | None = None,
        model_id: str = "anthropic.claude-3-5-sonnet-20241022-v2:0",
    ) -> None:
        self.enabled = enabled
        self.region = region
        self._client = client
        self.model_id = model_id

    def _runtime(self) -> Any:
        if self._client is not None:
            return self._client
        try:
            import boto3
        except ImportError as exc:  # pragma: no cover
            raise ProviderError("boto3 is required for Bedrock invocation") from exc
        self._client = boto3.client("bedrock-runtime", region_name=self.region)
        return self._client

    def _converse(
        self,
        *,
        model: str,
        messages: list[dict[str, Any]],
        temperature: float,
        max_tokens: int,
    ) -> ProviderResult:
        client = self._runtime()
        model_id = model if model and not model.startswith("bedrock-") else self.model_id
        if model == "bedrock-claude":
            model_id = self.model_id
        try:
            response = client.converse(
                modelId=model_id,
                messages=_to_bedrock_messages(messages),
                inferenceConfig={"maxTokens": max_tokens, "temperature": temperature},
            )
        except Exception as exc:
            raise ProviderError(f"Bedrock converse failed: {exc}") from exc
        output = ((response.get("output") or {}).get("message") or {}).get("content") or []
        text = "".join(part.get("text", "") for part in output if isinstance(part, dict))
        usage = response.get("usage") or {}
        return ProviderResult(
            content=text,
            model=model,
            provider=self.name,
            prompt_tokens=int(usage.get("inputTokens") or 0),
            completion_tokens=int(usage.get("outputTokens") or 0),
            finish_reason=str(response.get("stopReason") or "stop"),
            raw=response,
        )

    async def complete(
        self,
        *,
        model: str,
        messages: list[dict[str, Any]],
        temperature: float,
        max_tokens: int,
        tools: list[dict[str, Any]] | None = None,
    ) -> ProviderResult:
        del tools
        if not self.enabled:
            raise ProviderError(
                "Bedrock is disabled for local/CI. Set GCP_BEDROCK_ENABLED=true only with "
                "existing credentials; this control plane never provisions cloud resources."
            )
        return await asyncio.to_thread(
            self._converse,
            model=model,
            messages=messages,
            temperature=temperature,
            max_tokens=max_tokens,
        )

    async def stream(self, **kwargs: Any) -> AsyncIterator[str]:
        result = await self.complete(**kwargs)
        if result.content:
            yield result.content
