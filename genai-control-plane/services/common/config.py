"""Runtime configuration loaded from environment variables."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="GCP_", env_file=".env", extra="ignore")

    app_name: str = "genai-control-plane"
    host: str = "0.0.0.0"
    port: int = 8080
    default_provider: str = "mock"
    fallback_providers: str = "mock"
    provider_timeout_s: float = 8.0
    cache_enabled: bool = True
    cache_ttl_s: int = 300
    semantic_cache_threshold: float = 0.92
    redis_url: str | None = None
    qdrant_url: str | None = None
    pgvector_dsn: str | None = None
    database_url: str | None = None
    strict_backends: bool = False
    openai_api_key: str | None = Field(default=None, alias="OPENAI_API_KEY")
    openai_base_url: str = "https://api.openai.com/v1"
    anthropic_api_key: str | None = Field(default=None, alias="ANTHROPIC_API_KEY")
    anthropic_base_url: str = "https://api.anthropic.com"
    bedrock_region: str = "us-east-1"
    bedrock_enabled: bool = False
    vllm_base_url: str = "http://127.0.0.1:8001/v1"
    vllm_api_key: str = "local-vllm"
    otel_enabled: bool = True
    policy_path: Path = ROOT / "services" / "common" / "policy.yaml"
    prompts_dir: Path = ROOT / "evals" / "prompts"
    rag_seed_path: Path = ROOT / "services" / "agent_runtime" / "seed_documents.yaml"
    audit_log_path: Path = ROOT / "data" / "mcp_audit.jsonl"
    sandbox_timeout_s: float = 5.0
    sandbox_max_memory_mb: int = 256
    sandbox_allow_egress: bool = False
    sandbox_mode: str = "subprocess"
    oidc_hmac_secret: str = "local-dev-oidc-secret"
    oidc_jwks_url: str | None = None
    oidc_issuer: str | None = None
    oidc_audience: str | None = None

    def fallback_list(self) -> list[str]:
        return [item.strip() for item in self.fallback_providers.split(",") if item.strip()]


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
