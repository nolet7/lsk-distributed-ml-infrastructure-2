"""Multi-provider routing with automatic failover."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from typing import Any

from services.common.metrics import FALLBACKS
from services.common.telemetry import span
from services.llm_gateway.providers.base import LLMProvider, ProviderError, ProviderResult


class ProviderRouter:
    def __init__(
        self,
        providers: dict[str, LLMProvider],
        model_routes: dict[str, str],
        default_provider: str,
        fallbacks: list[str],
        timeout_s: float,
    ) -> None:
        self.providers = providers
        self.model_routes = model_routes
        self.default_provider = default_provider
        self.fallbacks = fallbacks
        self.timeout_s = timeout_s

    def chain_for(self, model: str, override: str | None = None) -> list[str]:
        primary = override or self.model_routes.get(model, self.default_provider)
        chain = [primary]
        for name in self.fallbacks:
            if name not in chain:
                chain.append(name)
        if "mock" not in chain:
            chain.append("mock")
        return chain

    async def complete(
        self,
        *,
        model: str,
        messages: list[dict[str, Any]],
        temperature: float,
        max_tokens: int,
        tools: list[dict[str, Any]] | None = None,
        provider_override: str | None = None,
    ) -> tuple[ProviderResult, str | None]:
        chain = self.chain_for(model, provider_override)
        last_error: Exception | None = None
        failed_from: str | None = None
        for index, name in enumerate(chain):
            provider = self.providers.get(name)
            if provider is None:
                continue
            try:
                with span("provider.complete", provider=name, model=model):
                    result = await asyncio.wait_for(
                        provider.complete(
                            model=model,
                            messages=messages,
                            temperature=temperature,
                            max_tokens=max_tokens,
                            tools=tools,
                        ),
                        timeout=self.timeout_s,
                    )
                fallback_from = failed_from if index > 0 else None
                if fallback_from:
                    FALLBACKS.labels(from_provider=fallback_from, to_provider=name).inc()
                return result, fallback_from
            except Exception as exc:  # noqa: BLE001 - failover must catch provider faults
                last_error = exc
                failed_from = name
                continue
        raise ProviderError(f"all providers failed: {last_error}")

    async def stream(
        self,
        *,
        model: str,
        messages: list[dict[str, Any]],
        temperature: float,
        max_tokens: int,
        tools: list[dict[str, Any]] | None = None,
        provider_override: str | None = None,
    ) -> tuple[AsyncIterator[str], str, str | None]:
        chain = self.chain_for(model, provider_override)
        last_error: Exception | None = None
        failed_from: str | None = None
        for index, name in enumerate(chain):
            provider = self.providers.get(name)
            if provider is None:
                continue
            try:
                with span("provider.stream", provider=name, model=model):
                    iterator = provider.stream(
                        model=model,
                        messages=messages,
                        temperature=temperature,
                        max_tokens=max_tokens,
                        tools=tools,
                    )
                    first = await asyncio.wait_for(iterator.__anext__(), timeout=self.timeout_s)

                async def gen(
                    head: str = first,
                    rest: AsyncIterator[str] = iterator,
                ) -> AsyncIterator[str]:
                    yield head
                    async for token in rest:
                        yield token

                fallback_from = failed_from if index > 0 else None
                if fallback_from:
                    FALLBACKS.labels(from_provider=fallback_from, to_provider=name).inc()
                return gen(), name, fallback_from
            except Exception as exc:  # noqa: BLE001
                last_error = exc
                failed_from = name
                continue
        raise ProviderError(f"all providers failed: {last_error}")
