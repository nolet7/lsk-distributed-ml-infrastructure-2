from fastapi.testclient import TestClient
from services.common.telemetry import (
    MAX_RECORDED_SPANS,
    recorded_spans,
    reset_spans,
    setup_tracing,
    span,
)


def test_control_plane_emits_spans(client: TestClient, admin_headers: dict[str, str]) -> None:
    reset_spans()
    setup_tracing()
    response = client.post(
        "/v1/chat/completions",
        json={"model": "mock-chat", "messages": [{"role": "user", "content": "trace me"}]},
        headers=admin_headers,
    )
    assert response.status_code == 200
    names = {item["name"] for item in recorded_spans()}
    assert "llm.complete" in names
    traces = client.get("/v1/traces", headers=admin_headers)
    assert traces.status_code == 200
    assert traces.json()["spans"]


def test_control_plane_span_buffer_is_bounded() -> None:
    reset_spans()
    setup_tracing()
    for index in range(MAX_RECORDED_SPANS + 25):
        with span("buffer.probe", index=index):
            pass
    assert len(recorded_spans()) == MAX_RECORDED_SPANS
