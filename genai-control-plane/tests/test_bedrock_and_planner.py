from __future__ import annotations

import pytest
from services.agent_runtime.hitl import HitlStore
from services.agent_runtime.rag import PermissionAwareRAG
from services.agent_runtime.runtime import AgentRuntime
from services.agent_runtime.sandbox import ToolSandbox
from services.common.cache import ResponseCache, build_cache_backend
from services.common.config import ROOT
from services.common.cost import CostLedger
from services.common.identity import IdentityStore, load_policy
from services.common.rate_limit import SlidingWindowRateLimiter
from services.llm_gateway.providers.bedrock import BedrockProvider
from services.llm_gateway.providers.mock import MockProvider
from services.llm_gateway.router import ProviderRouter
from services.llm_gateway.service import LlmGateway
from services.mcp_gateway.audit import AuditLog
from services.mcp_gateway.registry import default_registry
from services.mcp_gateway.service import McpGateway


class _FakeBedrock:
    def converse(self, **kwargs):
        assert kwargs["modelId"]
        return {
            "output": {"message": {"content": [{"text": "bedrock says hi"}]}},
            "usage": {"inputTokens": 3, "outputTokens": 4},
            "stopReason": "end_turn",
        }


@pytest.mark.asyncio
async def test_bedrock_converse_with_mocked_client() -> None:
    provider = BedrockProvider(enabled=True, region="us-east-1", client=_FakeBedrock())
    result = await provider.complete(
        model="bedrock-claude",
        messages=[{"role": "user", "content": "hello"}],
        temperature=0.0,
        max_tokens=32,
    )
    assert result.content == "bedrock says hi"
    assert result.provider == "bedrock"
    assert result.prompt_tokens == 3


@pytest.mark.asyncio
async def test_bedrock_disabled_without_credentials() -> None:
    provider = BedrockProvider(enabled=False, region="us-east-1")
    with pytest.raises(Exception, match="disabled"):
        await provider.complete(
            model="bedrock-claude",
            messages=[{"role": "user", "content": "hello"}],
            temperature=0.0,
            max_tokens=8,
        )


class _PlannerGateway:
    def __init__(self, inner: LlmGateway) -> None:
        self.inner = inner

    async def complete(self, principal, request):
        if request.response_format and request.response_format.get("type") == "json_object":
            from services.llm_gateway.schemas import ChatCompletionResponse, Usage

            return ChatCompletionResponse(
                id="plan-1",
                created=0,
                model=request.model,
                choices=[
                    {
                        "index": 0,
                        "message": {
                            "role": "assistant",
                            "content": (
                                '{"tool_name":"erp.lookup_invoice",'
                                '"tool_args":{"invoice_id":"INV-1001"}}'
                            ),
                        },
                        "finish_reason": "stop",
                    }
                ],
                usage=Usage(prompt_tokens=1, completion_tokens=1, total_tokens=2),
                provider="openai",
            )
        return await self.inner.complete(principal, request)


@pytest.mark.asyncio
async def test_llm_driven_tool_plan_for_non_mock_model() -> None:
    policy = load_policy(ROOT / "services" / "common" / "policy.yaml")
    identity = IdentityStore(policy)
    ledger = CostLedger(policy.model_pricing)
    limiter = SlidingWindowRateLimiter()
    cache = ResponseCache(build_cache_backend(None))
    router = ProviderRouter(
        providers={"mock": MockProvider()},
        model_routes=policy.model_routes,
        default_provider="mock",
        fallbacks=["mock"],
        timeout_s=2.0,
    )
    llm = LlmGateway(
        router=router,
        cache=cache,
        ledger=ledger,
        limiter=limiter,
        policy=policy,
        cache_enabled=False,
    )
    registry = default_registry()
    audit = AuditLog()
    hitl = HitlStore()
    mcp = McpGateway(registry, audit, limiter, policy, hitl)
    runtime = AgentRuntime(
        llm=_PlannerGateway(llm),
        rag=PermissionAwareRAG(),
        mcp=mcp,
        sandbox=ToolSandbox(
            timeout_s=2,
            max_memory_mb=128,
            allow_egress=False,
            allowlist=set(registry._tools),
            mode="in_process",
        ),
        hitl=hitl,
        policy=policy,
        identity_lookup=identity.authenticate_key,
    )
    principal = identity.authenticate_key("vk-platform-admin")
    result = await runtime.run("Need the vendor for INV-1001", principal, model="gpt-4o-mini")
    assert result["tool_name"] == "erp.lookup_invoice"
    assert result["tool_result"]["invoice_id"] == "INV-1001"
