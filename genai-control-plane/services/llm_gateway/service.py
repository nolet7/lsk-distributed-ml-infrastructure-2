"""Chat completion orchestration: authz, guardrails, cache, routing, cost."""

from __future__ import annotations

import json
import time
import uuid
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

from services.common.cache import ResponseCache
from services.common.config import get_settings
from services.common.cost import CostLedger
from services.common.identity import Principal
from services.common.metrics import COST, LATENCY, REQUESTS, TOKENS, TTFT, observe_cache
from services.common.rate_limit import SlidingWindowRateLimiter
from services.common.rbac import (
    effective_rpm,
    effective_spend_cap,
    effective_token_budget,
    require_model,
)
from services.common.telemetry import span
from services.guardrails.pipeline import inspect_input, inspect_output
from services.llm_gateway.router import ProviderRouter
from services.llm_gateway.schemas import ChatCompletionRequest, ChatCompletionResponse, Usage


class LlmGateway:
    def __init__(
        self,
        *,
        router: ProviderRouter,
        cache: ResponseCache,
        ledger: CostLedger,
        limiter: SlidingWindowRateLimiter,
        policy: Any,
        cache_enabled: bool = True,
        prompts_dir: Path | None = None,
    ) -> None:
        self.router = router
        self.cache = cache
        self.ledger = ledger
        self.limiter = limiter
        self.policy = policy
        self.cache_enabled = cache_enabled
        self.prompts_dir = prompts_dir or get_settings().prompts_dir

    def _authorize(self, principal: Principal, model: str) -> None:
        require_model(self.policy, principal, model)
        self.limiter.check(f"llm:{principal.key_id}", effective_rpm(self.policy, principal))
        self.ledger.assert_within_budget(
            principal.key_id,
            effective_token_budget(self.policy, principal),
            effective_spend_cap(self.policy, principal),
            extra_tokens=1,
            extra_cost=0.0,
        )

    def _cache_constraints(self, request: ChatCompletionRequest) -> dict[str, Any]:
        return {
            "response_format": request.response_format or {},
            "temperature": request.temperature,
            "max_tokens": request.max_tokens,
        }

    def _output_schema(self, request: ChatCompletionRequest) -> dict[str, Any] | None:
        if request.response_format and request.response_format.get("type") == "json_schema":
            return request.response_format.get("json_schema", {}).get("schema")
        return None

    def _record_usage(
        self,
        principal: Principal,
        model: str,
        prompt_tokens: int,
        completion_tokens: int,
        request_id: str,
    ) -> Usage:
        usage = Usage(
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=prompt_tokens + completion_tokens,
        )
        entry = self.ledger.record(
            key_id=principal.key_id,
            business_unit=principal.business_unit,
            subject=principal.subject,
            model=model,
            prompt_tokens=usage.prompt_tokens,
            completion_tokens=usage.completion_tokens,
            request_id=request_id,
        )
        TOKENS.labels(business_unit=principal.business_unit, direction="prompt").inc(
            usage.prompt_tokens
        )
        TOKENS.labels(business_unit=principal.business_unit, direction="completion").inc(
            usage.completion_tokens
        )
        COST.labels(business_unit=principal.business_unit).inc(entry.cost_usd)
        return usage

    def _apply_prompt(self, request: ChatCompletionRequest) -> ChatCompletionRequest:
        if not request.prompt_id:
            return request
        from evals.registry import resolve_prompt

        from services.llm_gateway.schemas import ChatMessage

        prompt = resolve_prompt(
            request.prompt_id,
            request.prompt_version,
            directory=self.prompts_dir,
        )
        template = str(prompt.get("template") or "").strip()
        messages = list(request.messages)
        if template:
            messages = [ChatMessage(role="system", content=template), *messages]
        return request.model_copy(update={"messages": messages})

    def _guard_messages(self, request: ChatCompletionRequest) -> list[dict[str, Any]]:
        guarded = []
        for message in request.messages:
            payload = message.model_dump()
            if isinstance(payload.get("content"), str) and payload["role"] in {"user", "system"}:
                decision = inspect_input(payload["content"])
                payload["content"] = decision.text
            guarded.append(payload)
        return guarded

    async def complete(
        self,
        principal: Principal,
        request: ChatCompletionRequest,
    ) -> ChatCompletionResponse:
        started = time.perf_counter()
        request_id = f"chatcmpl-{uuid.uuid4().hex[:12]}"
        with span("llm.complete", model=request.model, subject=principal.subject):
            request = self._apply_prompt(request)
            self._authorize(principal, request.model)
            messages = self._guard_messages(request)
            cache_meta: dict[str, Any] = {"hit": False}
            constraints = self._cache_constraints(request)
            schema = self._output_schema(request)
            if self.cache_enabled and not request.tools:
                lookup = self.cache.lookup(
                    request.model, messages, principal.key_id, constraints
                )
                observe_cache(lookup.hit, lookup.kind)
                if lookup.hit and lookup.payload:
                    cached = ChatCompletionResponse.model_validate(lookup.payload)
                    cached_text = cached.choices[0]["message"].get("content") or ""
                    inspect_output(cached_text, schema=schema)
                    cached.cache = {"hit": True, "kind": lookup.kind}
                    LATENCY.labels(route="chat").observe(time.perf_counter() - started)
                    REQUESTS.labels(
                        status="cache_hit",
                        model=request.model,
                        business_unit=principal.business_unit,
                    ).inc()
                    return cached
            else:
                observe_cache(False)

            result, fallback_from = await self.router.complete(
                model=request.model,
                messages=messages,
                temperature=request.temperature,
                max_tokens=request.max_tokens,
                tools=request.tools,
            )
            guarded = inspect_output(result.content, schema=schema)
            usage = self._record_usage(
                principal,
                request.model,
                result.prompt_tokens,
                result.completion_tokens,
                request_id,
            )
            message: dict[str, Any] = {"role": "assistant", "content": guarded.text}
            if result.tool_calls:
                message["tool_calls"] = result.tool_calls
                message["content"] = None
            response = ChatCompletionResponse(
                id=request_id,
                created=int(time.time()),
                model=request.model,
                choices=[
                    {
                        "index": 0,
                        "message": message,
                        "finish_reason": result.finish_reason,
                    }
                ],
                usage=usage,
                provider=result.provider,
                cache=cache_meta,
                fallback_from=fallback_from,
            )
            if self.cache_enabled and not request.tools:
                self.cache.store(
                    request.model,
                    messages,
                    principal.key_id,
                    response.model_dump(),
                    constraints,
                )
            LATENCY.labels(route="chat").observe(time.perf_counter() - started)
            REQUESTS.labels(
                status="ok",
                model=request.model,
                business_unit=principal.business_unit,
            ).inc()
            return response

    async def stream(
        self,
        principal: Principal,
        request: ChatCompletionRequest,
    ) -> AsyncIterator[str]:
        started = time.perf_counter()
        request_id = f"chatcmpl-stream-{uuid.uuid4().hex[:12]}"
        request = self._apply_prompt(request)
        self._authorize(principal, request.model)
        messages = self._guard_messages(request)
        schema = self._output_schema(request)
        iterator, provider, fallback_from = await self.router.stream(
            model=request.model,
            messages=messages,
            temperature=request.temperature,
            max_tokens=request.max_tokens,
            tools=request.tools,
        )
        collected: list[str] = []
        first_token_at: float | None = None
        async for token in iterator:
            if first_token_at is None:
                first_token_at = time.perf_counter()
            collected.append(token)
        raw = "".join(collected)
        guarded = inspect_output(raw, schema=schema)
        prompt_tokens = max(1, sum(len(str(m.get("content") or "").split()) for m in messages))
        completion_tokens = max(1, len(guarded.text.split()))
        self._record_usage(
            principal,
            request.model,
            prompt_tokens,
            completion_tokens,
            request_id,
        )
        if first_token_at is not None:
            TTFT.labels(model=request.model).observe(first_token_at - started)
        for token in guarded.text.split():
            chunk = {
                "id": request_id,
                "object": "chat.completion.chunk",
                "model": request.model,
                "provider": provider,
                "fallback_from": fallback_from,
                "choices": [
                    {"index": 0, "delta": {"content": token + " "}, "finish_reason": None}
                ],
            }
            yield f"data: {json.dumps(chunk)}\n\n"
        LATENCY.labels(route="chat_stream").observe(time.perf_counter() - started)
        REQUESTS.labels(
            status="ok",
            model=request.model,
            business_unit=principal.business_unit,
        ).inc()
        yield "data: [DONE]\n\n"
