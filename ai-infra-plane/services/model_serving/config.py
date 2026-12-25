"""Runtime configuration for the private model serving plane."""

from __future__ import annotations

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="AIP_", env_file=".env", extra="ignore")

    app_name: str = "ai-model-serving"
    host: str = "0.0.0.0"
    port: int = 8001
    replica_id: str = "primary"
    engine: str = "cpu"
    model_id: str = "local-cpu-llama"
    owned_by: str = "ai-infra-plane"
    api_key: str = "local-vllm"
    require_auth: bool = False
    vllm_base_url: str | None = None
    vllm_timeout_s: float = 8.0
    degrade_to_cpu: bool = True
    max_concurrent: int = 8
    max_queue: int = 32
    queue_timeout_s: float = 5.0
    stream_token_delay_s: float = 0.0
    inject_fault: bool = False
    drain: bool = False


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
