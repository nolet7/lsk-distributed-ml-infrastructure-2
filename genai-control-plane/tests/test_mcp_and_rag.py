from fastapi.testclient import TestClient


def test_mcp_list_and_rbac(
    client: TestClient,
    finance_headers: dict[str, str],
    hr_headers: dict[str, str],
) -> None:
    finance_tools = {
        tool["name"] for tool in client.get("/mcp/tools", headers=finance_headers).json()["tools"]
    }
    hr_tools = {
        tool["name"] for tool in client.get("/mcp/tools", headers=hr_headers).json()["tools"]
    }
    assert "erp.lookup_invoice" in finance_tools
    assert "erp.lookup_invoice" not in hr_tools


def test_mcp_invoice_lookup_and_audit(
    client: TestClient,
    finance_headers: dict[str, str],
    admin_headers: dict[str, str],
) -> None:
    response = client.post(
        "/mcp/tools/call",
        json={"name": "erp.lookup_invoice", "arguments": {"invoice_id": "INV-1001"}},
        headers=finance_headers,
    )
    assert response.status_code == 200
    assert response.json()["result"]["vendor"] == "Northwind Supplies"
    audit = client.get("/mcp/audit", headers=admin_headers)
    assert audit.status_code == 200
    assert audit.json()["records"]
    denied = client.post(
        "/mcp/tools/call",
        json={"name": "erp.lookup_invoice", "arguments": {"invoice_id": "INV-1001"}},
        headers={"Authorization": "Bearer vk-hr-partner"},
    )
    assert denied.status_code == 403


def test_mcp_schema_validation(client: TestClient, finance_headers: dict[str, str]) -> None:
    response = client.post(
        "/mcp/tools/call",
        json={"name": "erp.lookup_invoice", "arguments": {}},
        headers=finance_headers,
    )
    assert response.status_code == 400


def test_permission_aware_rag(
    client: TestClient,
    finance_headers: dict[str, str],
    hr_headers: dict[str, str],
) -> None:
    finance = client.post(
        "/v1/rag/query",
        json={"query": "invoice INV-1001 payment release purchase order"},
        headers=finance_headers,
    ).json()["hits"]
    hr = client.post(
        "/v1/rag/query",
        json={"query": "invoice INV-1001 payment release purchase order"},
        headers=hr_headers,
    ).json()["hits"]
    finance_blob = " ".join(hit["text"] for hit in finance)
    hr_blob = " ".join(hit["text"] for hit in hr)
    assert "INV-1001" in finance_blob
    assert "INV-1001" not in hr_blob
