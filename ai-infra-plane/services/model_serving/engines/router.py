"""Select the local CPU engine or the vLLM adapter."""

from __future__ import annotations

from services.model_serving.config import Settings
from services.model_serving.engines.base import InferenceEngine
from services.model_serving.engines.cpu import CpuEngine
from services.model_serving.engines.vllm import VllmEngine


def build_engine(settings: Settings) -> InferenceEngine:
    cpu = CpuEngine(token_delay_s=settings.stream_token_delay_s)
    engine_name = settings.engine.lower()
    if engine_name == "cpu" or not settings.vllm_base_url:
        return cpu
    if engine_name in {"vllm", "auto"}:
        return VllmEngine(
            base_url=settings.vllm_base_url,
            api_key=settings.api_key,
            timeout_s=settings.vllm_timeout_s,
            degrade_to_cpu=settings.degrade_to_cpu,
            cpu_engine=CpuEngine(token_delay_s=settings.stream_token_delay_s, degraded=True),
        )
    raise ValueError(f"unsupported engine: {settings.engine}")
