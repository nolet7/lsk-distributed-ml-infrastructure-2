"""Shared inference engine protocol."""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any, Protocol


class EngineError(Exception):
    """Raised when an inference backend cannot complete a request."""


@dataclass(frozen=True)
class GenerationResult:
    content: str
    prompt_tokens: int
    completion_tokens: int
    finish_reason: str
    engine: str
    degraded: bool = False


class InferenceEngine(Protocol):
    name: str

    async def ready(self) -> bool: ...

    async def generate(
        self,
        *,
        model: str,
        messages: list[dict[str, Any]],
        temperature: float,
        max_tokens: int,
    ) -> GenerationResult: ...

    def stream(
        self,
        *,
        model: str,
        messages: list[dict[str, Any]],
        temperature: float,
        max_tokens: int,
    ) -> AsyncIterator[str]: ...
