"""OpenAI-compatible vLLM adapter with optional CPU degradation."""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

import httpx

from services.model_serving.engines.base import EngineError, GenerationResult
from services.model_serving.engines.cpu import CpuEngine, _tokenize, iter_preserving_chunks


class VllmEngine:
    name = "vllm"

    def __init__(
        self,
        *,
        base_url: str,
        api_key: str | None,
        timeout_s: float,
        degrade_to_cpu: bool,
        cpu_engine: CpuEngine,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.timeout_s = timeout_s
        self.degrade_to_cpu = degrade_to_cpu
        self.cpu_engine = cpu_engine

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        return headers

    def _completions_url(self) -> str:
        if self.base_url.endswith("/v1"):
            return f"{self.base_url}/chat/completions"
        return f"{self.base_url}/v1/chat/completions"

    async def ready(self) -> bool:
        health_url = self.base_url.replace("/v1", "") + "/healthz"
        try:
            async with httpx.AsyncClient(timeout=self.timeout_s) as client:
                response = await client.get(health_url, headers=self._headers())
            return response.status_code < 500
        except httpx.HTTPError:
            return self.degrade_to_cpu

    async def generate(
        self,
        *,
        model: str,
        messages: list[dict[str, Any]],
        temperature: float,
        max_tokens: int,
    ) -> GenerationResult:
        payload = {
            "model": model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": False,
        }
        try:
            async with httpx.AsyncClient(timeout=self.timeout_s) as client:
                response = await client.post(
                    self._completions_url(),
                    headers=self._headers(),
                    json=payload,
                )
            if response.status_code >= 400:
                raise EngineError(f"vLLM HTTP {response.status_code}: {response.text[:200]}")
            data = response.json()
            choice = data["choices"][0]
            message = choice.get("message") or {}
            usage = data.get("usage") or {}
            content = message.get("content") or ""
            return GenerationResult(
                content=content,
                prompt_tokens=int(usage.get("prompt_tokens") or 0),
                completion_tokens=int(usage.get("completion_tokens") or len(_tokenize(content))),
                finish_reason=choice.get("finish_reason") or "stop",
                engine=self.name,
                degraded=False,
            )
        except (httpx.HTTPError, EngineError, KeyError, IndexError, ValueError) as exc:
            if not self.degrade_to_cpu:
                raise EngineError(f"vLLM backend failed: {exc}") from exc
            degraded = await self.cpu_engine.generate(
                model=model,
                messages=messages,
                temperature=temperature,
                max_tokens=max_tokens,
            )
            return GenerationResult(
                content=degraded.content,
                prompt_tokens=degraded.prompt_tokens,
                completion_tokens=degraded.completion_tokens,
                finish_reason=degraded.finish_reason,
                engine="cpu",
                degraded=True,
            )

    async def stream(
        self,
        *,
        model: str,
        messages: list[dict[str, Any]],
        temperature: float,
        max_tokens: int,
    ) -> AsyncIterator[str]:
        result = await self.generate(
            model=model,
            messages=messages,
            temperature=temperature,
            max_tokens=max_tokens,
        )
        for chunk in iter_preserving_chunks(result.content):
            yield chunk
