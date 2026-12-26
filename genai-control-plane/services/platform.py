"""Process-wide wiring for the control plane."""

from __future__ import annotations

from services.agent_runtime.hitl import HitlStore
from services.agent_runtime.rag import PermissionAwareRAG
from services.agent_runtime.runtime import AgentRuntime
from services.agent_runtime.sandbox import ToolSandbox
from services.agent_runtime.vectorstore import build_vector_store
from services.common.cache import ResponseCache, build_cache_backend
from services.common.config import Settings, get_settings
from services.common.cost import CostLedger
from services.common.identity import IdentityStore, load_policy
from services.common.rate_limit import SlidingWindowRateLimiter
from services.common.telemetry import setup_tracing
from services.llm_gateway.providers.anthropic import AnthropicProvider
from services.llm_gateway.providers.bedrock import BedrockProvider
from services.llm_gateway.providers.mock import FailingProvider, MockProvider
from services.llm_gateway.providers.openai_compat import OpenAICompatProvider
from services.llm_gateway.router import ProviderRouter
from services.llm_gateway.service import LlmGateway
from services.mcp_gateway.audit import AuditLog
from services.mcp_gateway.registry import ToolSpec, default_registry
from services.mcp_gateway.service import McpGateway


class Platform:
    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        setup_tracing(self.settings.app_name)
        self.policy = load_policy(self.settings.policy_path)
        self.identity = IdentityStore(self.policy)
        self.limiter = SlidingWindowRateLimiter()
        self.ledger = CostLedger(self.policy.model_pricing)
        backend = build_cache_backend(self.settings.redis_url)
        self.cache = ResponseCache(
            backend,
            ttl_s=self.settings.cache_ttl_s,
            semantic_threshold=self.settings.semantic_cache_threshold,
        )
        timeout = self.settings.provider_timeout_s
        self.providers = {
            "mock": MockProvider(),
            "failing": FailingProvider(),
            "openai": OpenAICompatProvider(
                name="openai",
                base_url=self.settings.openai_base_url,
                api_key=self.settings.openai_api_key,
                timeout_s=timeout,
            ),
            "anthropic": AnthropicProvider(
                api_key=self.settings.anthropic_api_key,
                base_url=self.settings.anthropic_base_url,
                timeout_s=timeout,
            ),
            "bedrock": BedrockProvider(
                enabled=self.settings.bedrock_enabled,
                region=self.settings.bedrock_region,
            ),
            "vllm": OpenAICompatProvider(
                name="vllm",
                base_url=self.settings.vllm_base_url,
                api_key=self.settings.vllm_api_key,
                timeout_s=timeout,
            ),
        }
        self.router = ProviderRouter(
            providers=self.providers,
            model_routes=self.policy.model_routes,
            default_provider=self.settings.default_provider,
            fallbacks=self.settings.fallback_list(),
            timeout_s=timeout,
        )
        self.llm = LlmGateway(
            router=self.router,
            cache=self.cache,
            ledger=self.ledger,
            limiter=self.limiter,
            policy=self.policy,
            cache_enabled=self.settings.cache_enabled,
            prompts_dir=self.settings.prompts_dir,
        )
        self.vector_store = build_vector_store(
            self.settings.qdrant_url,
            self.settings.pgvector_dsn,
        )
        self.rag = PermissionAwareRAG(store=self.vector_store)
        if self.settings.rag_seed_path.exists():
            self.rag.load_seed(self.settings.rag_seed_path)
        self.registry = default_registry()
        self.registry.register(
            ToolSpec(
                name="rag.search",
                description="Permission-aware hybrid RAG search",
                input_schema={
                    "type": "object",
                    "properties": {
                        "query": {"type": "string"},
                        "k": {"type": "integer", "minimum": 1, "maximum": 8},
                    },
                    "required": ["query"],
                    "additionalProperties": False,
                },
                handler=self._rag_search_unbound,
            )
        )
        self.audit = AuditLog(self.settings.audit_log_path)
        self.hitl = HitlStore()
        self.mcp = McpGateway(self.registry, self.audit, self.limiter, self.policy, self.hitl)
        allowlist = set(self.registry._tools)
        self.sandbox = ToolSandbox(
            timeout_s=self.settings.sandbox_timeout_s,
            max_memory_mb=self.settings.sandbox_max_memory_mb,
            allow_egress=self.settings.sandbox_allow_egress,
            allowlist=allowlist,
        )
        self.agent = AgentRuntime(
            llm=self.llm,
            rag=self.rag,
            mcp=self.mcp,
            sandbox=self.sandbox,
            hitl=self.hitl,
            policy=self.policy,
            identity_lookup=self.identity.authenticate_key,
            prompts_dir=self.settings.prompts_dir,
        )

    def _rag_search_unbound(self, query: str, k: int = 3) -> dict:
        # Bound at call time by the HTTP layer; default search uses admin visibility
        # only when invoked without a principal. HTTP handlers pass principal-aware search.
        principal = self.identity.authenticate_key("vk-platform-admin")
        hits = self.rag.retrieve(query, principal, self.policy, k=k)
        return {"hits": hits}


_PLATFORM: Platform | None = None


def get_platform() -> Platform:
    global _PLATFORM
    if _PLATFORM is None:
        _PLATFORM = Platform()
    return _PLATFORM


def reset_platform() -> Platform:
    global _PLATFORM
    get_settings.cache_clear()
    _PLATFORM = Platform()
    return _PLATFORM
