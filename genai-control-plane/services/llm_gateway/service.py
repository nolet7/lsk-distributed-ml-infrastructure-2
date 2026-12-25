"""Chat completion orchestration: authz, guardrails, cache, routing, cost."""

from __future__ import annotations

import json
import time
import uuid
from collections.abc import AsyncIterator
from typing import Any

from services.common.cache import ResponseCache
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
    ) -> None:
        self.router = router
        self.cache = cache
        self.ledger = ledger
        self.limiter = limiter
        self.policy = policy
        self.cache_enabled = cache_enabled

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
            self._authorize(principal, request.model)
            messages = self._guard_messages(request)
            cache_meta: dict[str, Any] = {"hit": False}
            if self.cache_enabled and not request.tools:
                lookup = self.cache.lookup(request.model, messages, principal.key_id)
                observe_cache(lookup.hit, lookup.kind)
                if lookup.hit and lookup.payload:
                    cached = ChatCompletionResponse.model_validate(lookup.payload)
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
            schema = None
            if request.response_format and request.response_format.get("type") == "json_schema":
                schema = request.response_format.get("json_schema", {}).get("schema")
            guarded = inspect_output(result.content, schema=schema)
            usage = Usage(
                prompt_tokens=result.prompt_tokens,
                completion_tokens=result.completion_tokens,
                total_tokens=result.prompt_tokens + result.completion_tokens,
            )
            entry = self.ledger.record(
                key_id=principal.key_id,
                business_unit=principal.business_unit,
                subject=principal.subject,
                model=request.model,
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
        self._authorize(principal, request.model)
        messages = self._guard_messages(request)
        iterator, provider, fallback_from = await self.router.stream(
            model=request.model,
            messages=messages,
            temperature=request.temperature,
            max_tokens=request.max_tokens,
            tools=request.tools,
        )
        first = True
        collected: list[str] = []
        async for token in iterator:
            if first:
                TTFT.labels(model=request.model).observe(time.perf_counter() - started)
                first = False
            collected.append(token)
            chunk = {
                "id": f"chatcmpl-stream-{uuid.uuid4().hex[:8]}",
                "object": "chat.completion.chunk",
                "model": request.model,
                "provider": provider,
                "fallback_from": fallback_from,
                "choices": [{"index": 0, "delta": {"content": token}, "finish_reason": None}],
            }
            yield f"data: {json.dumps(chunk)}\n\n"
        text = inspect_output("".join(collected)).text
        del text
        LATENCY.labels(route="chat_stream").observe(time.perf_counter() - started)
        yield "data: [DONE]\n\n"
