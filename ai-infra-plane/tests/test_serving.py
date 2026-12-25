"""OpenAI-compatible serving, SSE, metrics, and concurrency checks."""

from __future__ import annotations

import asyncio

import httpx
import pytest
from httpx import ASGITransport
from services.model_serving.app import create_app
from services.model_serving.config import Settings


@pytest.mark.asyncio
async def test_health_ready_and_models(client: httpx.AsyncClient) -> None:
    health = await client.get("/healthz")
    ready = await client.get("/readyz")
    models = await client.get("/v1/models")
    assert health.status_code == 200
    assert health.json()["status"] == "ok"
    assert ready.status_code == 200
    assert ready.json()["engine"] == "cpu"
    assert models.status_code == 200
    assert models.json()["data"][0]["id"] == "local-cpu-llama"


@pytest.mark.asyncio
async def test_chat_completions_openai_shape(client: httpx.AsyncClient) -> None:
    response = await client.post(
        "/v1/chat/completions",
        headers={"Authorization": "Bearer local-vllm"},
        json={
            "model": "local-cpu-llama",
            "messages": [{"role": "user", "content": "Summarize the staging invoice policy"}],
            "max_tokens": 64,
        },
    )
    assert response.status_code == 200
    body = response.json()
    assert body["object"] == "chat.completion"
    assert body["choices"][0]["message"]["role"] == "assistant"
    assert "CPU-LOCAL[local-cpu-llama]" in body["choices"][0]["message"]["content"]
    assert body["usage"]["total_tokens"] >= 1
    assert body["engine"] == "cpu"
    assert body["replica_id"] == "primary"


@pytest.mark.asyncio
async def test_sse_streaming(client: httpx.AsyncClient) -> None:
    async with client.stream(
        "POST",
        "/v1/chat/completions",
        json={
            "model": "local-cpu-llama",
            "messages": [{"role": "user", "content": "stream tokens please"}],
            "stream": True,
        },
    ) as response:
        assert response.status_code == 200
        payload = ""
        async for chunk in response.aiter_text():
            payload += chunk
    assert "data: " in payload
    assert "chat.completion.chunk" in payload
    assert "data: [DONE]" in payload


@pytest.mark.asyncio
async def test_metrics_include_ttft_and_active_requests(client: httpx.AsyncClient) -> None:
    await client.post(
        "/v1/chat/completions",
        json={"messages": [{"role": "user", "content": "metrics probe"}]},
    )
    metrics = await client.get("/metrics")
    assert metrics.status_code == 200
    text = metrics.text
    assert "serving_requests_total" in text
    assert "serving_ttft_seconds" in text
    assert "serving_tokens_per_second" in text
    assert "serving_active_requests" in text
    assert "serving_errors_total" in text


@pytest.mark.asyncio
async def test_auth_required_when_enabled() -> None:
    app = create_app(Settings(require_auth=True, api_key="local-vllm"))
    transport = ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://serving.test") as client:
        denied = await client.get("/v1/models")
        allowed = await client.get("/v1/models", headers={"Authorization": "Bearer local-vllm"})
    assert denied.status_code == 401
    assert allowed.status_code == 200


@pytest.mark.asyncio
async def test_concurrent_load_stays_successful() -> None:
    app = create_app(Settings(max_concurrent=4, max_queue=16, queue_timeout_s=2.0))
    transport = ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://serving.test") as client:

        async def _one(index: int) -> int:
            response = await client.post(
                "/v1/chat/completions",
                json={"messages": [{"role": "user", "content": f"load {index}"}]},
            )
            return response.status_code

        statuses = await asyncio.gather(*[_one(index) for index in range(20)])
    assert statuses == [200] * 20
