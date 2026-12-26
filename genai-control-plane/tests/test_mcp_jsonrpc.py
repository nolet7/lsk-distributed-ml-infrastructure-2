from fastapi.testclient import TestClient
from services.mcp_gateway.jsonrpc import FORBIDDEN, INVALID_PARAMS, METHOD_NOT_FOUND


def _rpc(
    client: TestClient,
    headers: dict[str, str],
    method: str,
    params: dict | None = None,
    rpc_id: int = 1,
):
    return client.post(
        "/mcp/rpc",
        json={"jsonrpc": "2.0", "id": rpc_id, "method": method, "params": params or {}},
        headers=headers,
    )


def test_jsonrpc_initialize(client: TestClient, admin_headers: dict[str, str]) -> None:
    response = _rpc(
        client,
        admin_headers,
        "initialize",
        {"protocolVersion": "2024-11-05", "capabilities": {}, "clientInfo": {"name": "test"}},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["jsonrpc"] == "2.0"
    assert body["result"]["serverInfo"]["name"] == "genai-control-plane-mcp"
    assert "tools" in body["result"]["capabilities"]


def test_jsonrpc_tools_list_is_rbac_filtered(
    client: TestClient,
    finance_headers: dict[str, str],
    hr_headers: dict[str, str],
) -> None:
    finance_tools = _rpc(client, finance_headers, "tools/list").json()["result"]["tools"]
    hr_tools = _rpc(client, hr_headers, "tools/list").json()["result"]["tools"]
    finance = {tool["name"] for tool in finance_tools}
    hr = {tool["name"] for tool in hr_tools}
    assert "erp.lookup_invoice" in finance
    assert "erp.lookup_invoice" not in hr
    assert "rag.search" in hr


def test_jsonrpc_tools_call_allowed_and_denied(
    client: TestClient,
    finance_headers: dict[str, str],
    hr_headers: dict[str, str],
    admin_headers: dict[str, str],
) -> None:
    allowed = _rpc(
        client,
        finance_headers,
        "tools/call",
        {"name": "erp.lookup_invoice", "arguments": {"invoice_id": "INV-1001"}},
    )
    assert allowed.status_code == 200
    result = allowed.json()["result"]["structuredContent"]["result"]
    assert result["vendor"] == "Northwind Supplies"
    denied = _rpc(
        client,
        hr_headers,
        "tools/call",
        {"name": "erp.lookup_invoice", "arguments": {"invoice_id": "INV-1001"}},
    )
    assert denied.status_code == 200
    assert denied.json()["error"]["code"] == FORBIDDEN
    audit = client.get("/mcp/audit", headers=admin_headers)
    assert audit.json()["records"]


def test_jsonrpc_high_impact_requires_hitl(
    client: TestClient,
    eng_headers: dict[str, str],
) -> None:
    response = _rpc(
        client,
        eng_headers,
        "tools/call",
        {
            "name": "calendar.create_event",
            "arguments": {"title": "bypass", "when": "2026-12-26T15:00:00Z"},
        },
    )
    assert response.status_code == 200
    assert response.json()["error"]["code"] == FORBIDDEN
    assert "HITL" in response.json()["error"]["message"]


def test_jsonrpc_invalid_method_and_params(
    client: TestClient,
    finance_headers: dict[str, str],
) -> None:
    missing = _rpc(client, finance_headers, "tools/unknown")
    assert missing.json()["error"]["code"] == METHOD_NOT_FOUND
    bad_params = _rpc(client, finance_headers, "tools/call", {"arguments": {}})
    assert bad_params.json()["error"]["code"] == INVALID_PARAMS
    invalid = client.post(
        "/mcp/rpc",
        json={"id": 9, "method": "tools/list"},
        headers=finance_headers,
    )
    assert invalid.json()["error"]["code"] == -32600
