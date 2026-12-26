"""Deterministic CPU-only engine for local development and CI."""

from __future__ import annotations

import asyncio
import re
from collections.abc import AsyncIterator, Iterator
from typing import Any

from services.model_serving.engines.base import GenerationResult


def _prompt_text(messages: list[dict[str, Any]]) -> str:
    parts: list[str] = []
    for message in messages:
        content = message.get("content") or ""
        parts.append(str(content))
    return " ".join(parts).strip()


def _tokenize(text: str) -> list[str]:
    return [token for token in text.split() if token]


def iter_preserving_chunks(text: str) -> Iterator[str]:
    """Yield chunks that concatenate back to the original completion text."""
    if not text:
        return
    yield from (match.group(0) for match in re.finditer(r"\S+\s*|\s+", text))


class CpuEngine:
    name = "cpu"

    def __init__(self, *, token_delay_s: float = 0.0, degraded: bool = False) -> None:
        self.token_delay_s = token_delay_s
        self.degraded = degraded

    async def ready(self) -> bool:
        return True

    def _complete_text(self, model: str, messages: list[dict[str, Any]], max_tokens: int) -> str:
        prompt = _prompt_text(messages) or "empty-prompt"
        clipped = prompt[:240]
        body = f"CPU-LOCAL[{model}]: {clipped}"
        tokens = _tokenize(body)
        if max_tokens > 0:
            tokens = tokens[:max_tokens]
        return " ".join(tokens)

    async def generate(
        self,
        *,
        model: str,
        messages: list[dict[str, Any]],
        temperature: float,
        max_tokens: int,
    ) -> GenerationResult:
        del temperature
        prompt_tokens = max(1, len(_tokenize(_prompt_text(messages))))
        content = self._complete_text(model, messages, max_tokens)
        completion_tokens = max(1, len(_tokenize(content)))
        return GenerationResult(
            content=content,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            finish_reason="stop",
            engine=self.name,
            degraded=self.degraded,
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
            if self.token_delay_s:
                await asyncio.sleep(self.token_delay_s)
            yield chunk
