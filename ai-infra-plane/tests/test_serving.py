"""OpenAI-compatible serving, SSE, metrics, and concurrency checks."""

from __future__ import annotations

import asyncio
import json
import socket

import httpx
import pytest
import uvicorn
from httpx import ASGITransport
from services.model_serving.app import create_app
from services.model_serving.config import Settings
from services.model_serving.engines.cpu import iter_preserving_chunks


def _reconstruct_sse_content(payload: str) -> str:
    parts: list[str] = []
    for line in payload.splitlines():
        if not line.startswith("data: ") or line == "data: [DONE]":
            continue
        chunk = json.loads(line.removeprefix("data: "))
        delta = chunk["choices"][0].get("delta") or {}
        if delta.get("content"):
            parts.append(delta["content"])
    return "".join(parts)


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
    reconstructed = _reconstruct_sse_content(payload)
    unary = await client.post(
        "/v1/chat/completions",
        json={
            "model": "local-cpu-llama",
            "messages": [{"role": "user", "content": "stream tokens please"}],
        },
    )
    assert reconstructed == unary.json()["choices"][0]["message"]["content"]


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


@pytest.mark.asyncio
async def test_streaming_holds_concurrency_slot() -> None:
    app = create_app(
        Settings(max_concurrent=1, max_queue=0, queue_timeout_s=0.2, stream_token_delay_s=0.05)
    )
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
    server = uvicorn.Server(config)
    task = asyncio.create_task(server.serve())
    try:
        for _ in range(50):
            if server.started:
                break
            await asyncio.sleep(0.05)
        assert server.started
        async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}") as client:
            async with client.stream(
                "POST",
                "/v1/chat/completions",
                json={
                    "messages": [{"role": "user", "content": "hold the slot while streaming"}],
                    "stream": True,
                },
            ) as first:
                assert first.status_code == 200
                stream_iter = first.aiter_bytes()
                first_chunk = await stream_iter.__anext__()
                assert first_chunk
                blocked = await client.post(
                    "/v1/chat/completions",
                    json={"messages": [{"role": "user", "content": "second request"}]},
                )
                async for _ in stream_iter:
                    pass
        assert blocked.status_code == 429
    finally:
        server.should_exit = True
        await task


def test_preserving_chunks_keep_backend_whitespace() -> None:
    original = "def add(a, b):\n    return a  +  b\n"
    assert "".join(iter_preserving_chunks(original)) == original
