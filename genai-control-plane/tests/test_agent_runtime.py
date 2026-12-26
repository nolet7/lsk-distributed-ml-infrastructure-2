from fastapi.testclient import TestClient


def test_agent_invoice_tool_path(client: TestClient, finance_headers: dict[str, str]) -> None:
    response = client.post(
        "/v1/agents/run",
        json={"query": "Look up invoice INV-1001"},
        headers=finance_headers,
    )
    assert response.status_code == 200
    body = response.json()
    assert body["tool_name"] == "erp.lookup_invoice"
    assert body["status"] == "completed"
    assert "Northwind" in body["answer"] or "INV-1001" in str(body.get("tool_result"))


def test_agent_hitl_for_high_impact(
    client: TestClient,
    eng_headers: dict[str, str],
    admin_headers: dict[str, str],
) -> None:
    response = client.post(
        "/v1/agents/run",
        json={"query": "Please create event for Friday review"},
        headers=eng_headers,
    )
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "awaiting_approval"
    approval_id = body["approval_id"]
    self_approve = client.post(
        f"/v1/agents/approvals/{approval_id}",
        json={"approve": True, "decided_by": "casey-manager"},
        headers=eng_headers,
    )
    assert self_approve.status_code == 403
    decided = client.post(
        f"/v1/agents/approvals/{approval_id}",
        json={"approve": True, "decided_by": "ignored-free-text"},
        headers=admin_headers,
    )
    assert decided.status_code == 200
    assert decided.json()["status"] == "completed"
    assert decided.json()["decided_by"] == "dana@examplecorp.com"
    assert decided.json()["tool_result"]["created"] is True


def test_platform_admin_cannot_self_approve(
    client: TestClient,
    admin_headers: dict[str, str],
) -> None:
    response = client.post(
        "/v1/agents/run",
        json={"query": "Please create event for Friday review"},
        headers=admin_headers,
    )
    assert response.status_code == 200
    approval_id = response.json()["approval_id"]
    self_approve = client.post(
        f"/v1/agents/approvals/{approval_id}",
        json={"approve": True},
        headers=admin_headers,
    )
    assert self_approve.status_code == 403
    assert "self-approval" in self_approve.json()["detail"]


def test_agent_enforces_model_entitlement(client: TestClient, hr_headers: dict[str, str]) -> None:
    response = client.post(
        "/v1/agents/run",
        json={"query": "Summarize leave policy", "model": "mock-large"},
        headers=hr_headers,
    )
    assert response.status_code == 403


def test_direct_high_impact_mcp_requires_approval(
    client: TestClient,
    eng_headers: dict[str, str],
) -> None:
    response = client.post(
        "/mcp/tools/call",
        json={
            "name": "calendar.create_event",
            "arguments": {"title": "bypass", "when": "2026-12-26T15:00:00Z"},
        },
        headers=eng_headers,
    )
    assert response.status_code == 403


def test_metrics_and_health(client: TestClient, admin_headers: dict[str, str]) -> None:
    assert client.get("/health").json()["status"] == "ok"
    assert client.get("/healthz").json()["status"] == "ok"
    assert client.get("/readyz").json()["status"] == "ok"
    client.post(
        "/v1/chat/completions",
        json={"model": "mock-chat", "messages": [{"role": "user", "content": "metrics"}]},
        headers=admin_headers,
    )
    metrics = client.get("/metrics")
    assert metrics.status_code == 200
    assert "genai_requests_total" in metrics.text
    traces = client.get("/v1/traces", headers=admin_headers)
    assert traces.status_code == 200
