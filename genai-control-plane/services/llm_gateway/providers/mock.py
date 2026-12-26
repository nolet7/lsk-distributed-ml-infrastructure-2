"""Deterministic CPU-only local provider for development and CI."""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import AsyncIterator
from typing import Any

from services.llm_gateway.providers.base import LLMProvider, ProviderError, ProviderResult

INVOICE_RE = re.compile(r"invoice\s+([A-Z0-9-]+)", re.I)
INCIDENT_RE = re.compile(r"incident\s+([A-Z0-9-]+)", re.I)


def _last_user(messages: list[dict[str, Any]]) -> str:
    for message in reversed(messages):
        if message.get("role") == "user" and isinstance(message.get("content"), str):
            return message["content"]
    return ""


def _tool_result_text(messages: list[dict[str, Any]]) -> str | None:
    for message in reversed(messages):
        if message.get("role") == "tool" and isinstance(message.get("content"), str):
            return message["content"]
    return None


class MockProvider(LLMProvider):
    name = "mock"

    def __init__(self, fail: bool = False, delay_s: float = 0.0) -> None:
        self.fail = fail
        self.delay_s = delay_s

    async def complete(
        self,
        *,
        model: str,
        messages: list[dict[str, Any]],
        temperature: float,
        max_tokens: int,
        tools: list[dict[str, Any]] | None = None,
    ) -> ProviderResult:
        del temperature, max_tokens
        if self.delay_s:
            await asyncio.sleep(self.delay_s)
        if self.fail:
            raise ProviderError("mock provider forced failure")
        user = _last_user(messages)
        if "FAIL_PRIMARY" in user and self.name == "mock":
            # Dedicated chaos path is handled by FailingProvider; keep mock healthy.
            pass
        tool_text = _tool_result_text(messages)
        prompt_tokens = max(1, sum(len(str(m.get("content") or "").split()) for m in messages))
        if tool_text:
            content = f"Grounded answer based on tool result: {tool_text}"
            return ProviderResult(
                content=content,
                model=model,
                provider=self.name,
                prompt_tokens=prompt_tokens,
                completion_tokens=max(1, len(content.split())),
            )
        if tools:
            invoice = INVOICE_RE.search(user)
            incident = INCIDENT_RE.search(user)
            if invoice:
                call = {
                    "id": "call_invoice",
                    "type": "function",
                    "function": {
                        "name": "erp.lookup_invoice",
                        "arguments": json.dumps({"invoice_id": invoice.group(1).upper()}),
                    },
                }
                return ProviderResult(
                    content="",
                    model=model,
                    provider=self.name,
                    prompt_tokens=prompt_tokens,
                    completion_tokens=8,
                    finish_reason="tool_calls",
                    tool_calls=[call],
                )
            if incident:
                call = {
                    "id": "call_incident",
                    "type": "function",
                    "function": {
                        "name": "servicenow.get_incident",
                        "arguments": json.dumps({"incident_id": incident.group(1).upper()}),
                    },
                }
                return ProviderResult(
                    content="",
                    model=model,
                    provider=self.name,
                    prompt_tokens=prompt_tokens,
                    completion_tokens=8,
                    finish_reason="tool_calls",
                    tool_calls=[call],
                )
        if "emit_pii" in user.lower():
            content = "Contact leak@examplecorp.com for the record"
        elif "return json" in user.lower():
            content = json.dumps({"answer": "ok", "grounded": True})
        elif "rag context:" in user.lower():
            content = (
                "According to the retrieved policy context, "
                + user.split("RAG context:", 1)[-1].strip()[:240]
            )
        else:
            content = f"mock:{model}: {user.strip() or 'hello'}"
        return ProviderResult(
            content=content,
            model=model,
            provider=self.name,
            prompt_tokens=prompt_tokens,
            completion_tokens=max(1, len(content.split())),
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
        text = result.content or json.dumps({"tool_calls": result.tool_calls})
        for token in text.split():
            await asyncio.sleep(0)
            yield token + " "


class FailingProvider(LLMProvider):
    name = "failing"

    async def complete(self, **kwargs: Any) -> ProviderResult:
        del kwargs
        raise ProviderError("primary provider unavailable")

    async def stream(self, **kwargs: Any) -> AsyncIterator[str]:
        del kwargs
        raise ProviderError("primary provider unavailable")
        yield ""  # pragma: no cover
