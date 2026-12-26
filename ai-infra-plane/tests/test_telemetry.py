import httpx
import pytest
from services.model_serving.telemetry import (
    MAX_RECORDED_SPANS,
    recorded_spans,
    reset_spans,
    setup_tracing,
    span,
)


@pytest.mark.asyncio
async def test_serving_emits_completion_and_stream_spans(client: httpx.AsyncClient) -> None:
    reset_spans()
    setup_tracing()
    unary = await client.post(
        "/v1/chat/completions",
        json={"messages": [{"role": "user", "content": "trace unary"}]},
    )
    assert unary.status_code == 200
    async with client.stream(
        "POST",
        "/v1/chat/completions",
        json={"messages": [{"role": "user", "content": "trace stream"}], "stream": True},
    ) as response:
        assert response.status_code == 200
        async for _ in response.aiter_text():
            pass
    names = {item["name"] for item in recorded_spans()}
    assert "serving.complete" in names
    assert "serving.stream" in names
    traces = await client.get("/v1/traces")
    assert traces.status_code == 200
    assert traces.json()["spans"]


def test_serving_span_buffer_is_bounded() -> None:
    reset_spans()
    setup_tracing()
    for index in range(MAX_RECORDED_SPANS + 25):
        with span("buffer.probe", index=index):
            pass
    assert len(recorded_spans()) == MAX_RECORDED_SPANS
