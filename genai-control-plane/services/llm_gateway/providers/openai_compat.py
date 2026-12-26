"""OpenAI-compatible adapter used for OpenAI and private vLLM backends."""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

import httpx

from services.llm_gateway.providers.base import (
    LLMProvider,
    ProviderError,
    ProviderResult,
    ProviderTimeout,
)


class OpenAICompatProvider(LLMProvider):
    def __init__(
        self,
        *,
        name: str,
        base_url: str,
        api_key: str | None,
        timeout_s: float,
    ) -> None:
        self.name = name
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.timeout_s = timeout_s

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        return headers

    async def complete(
        self,
        *,
        model: str,
        messages: list[dict[str, Any]],
        temperature: float,
        max_tokens: int,
        tools: list[dict[str, Any]] | None = None,
    ) -> ProviderResult:
        if self.name == "openai" and not self.api_key:
            raise ProviderError("OPENAI_API_KEY is not configured")
        payload: dict[str, Any] = {
            "model": model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        if tools:
            payload["tools"] = tools
        try:
            async with httpx.AsyncClient(timeout=self.timeout_s) as client:
                response = await client.post(
                    f"{self.base_url}/chat/completions",
                    headers=self._headers(),
                    json=payload,
                )
        except httpx.TimeoutException as exc:
            raise ProviderTimeout(f"{self.name} timed out") from exc
        except httpx.HTTPError as exc:
            raise ProviderError(f"{self.name} request failed: {exc}") from exc
        if response.status_code >= 400:
            raise ProviderError(f"{self.name} HTTP {response.status_code}: {response.text[:200]}")
        data = response.json()
        choice = data["choices"][0]
        message = choice.get("message", {})
        usage = data.get("usage") or {}
        return ProviderResult(
            content=message.get("content") or "",
            model=data.get("model", model),
            provider=self.name,
            prompt_tokens=int(usage.get("prompt_tokens") or 0),
            completion_tokens=int(usage.get("completion_tokens") or 0),
            finish_reason=choice.get("finish_reason") or "stop",
            tool_calls=message.get("tool_calls") or [],
            raw=data,
        )

    async def stream(
        self,
        *,
        model: str,
        messages: list[dict[str, Any]],
        temperature: float,
        max_tokens: int,
        tools: list[dict[str, Any]] | None = None,
    ) -> AsyncIterator[str]:
        result = await self.complete(
            model=model,
            messages=messages,
            temperature=temperature,
            max_tokens=max_tokens,
            tools=tools,
        )
        for token in (result.content or "").split():
            yield token + " "
