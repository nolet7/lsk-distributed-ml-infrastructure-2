"""Simulated read-only enterprise connectors for local end-to-end testing."""

from __future__ import annotations

from typing import Any

INVOICES = {
    "INV-1001": {
        "invoice_id": "INV-1001",
        "vendor": "Northwind Supplies",
        "amount_usd": 1840.50,
        "status": "approved",
        "cost_center": "FIN-AP",
    },
    "INV-1002": {
        "invoice_id": "INV-1002",
        "vendor": "Contoso Logistics",
        "amount_usd": 920.00,
        "status": "pending",
        "cost_center": "FIN-AP",
    },
}

INCIDENTS = {
    "INC-2048": {
        "incident_id": "INC-2048",
        "severity": "P2",
        "service": "payments-api",
        "state": "in_progress",
        "summary": "Elevated 5xx on checkout after cache failover",
    }
}

TABLES = {
    "finance.spend_daily": [
        {"day": "2026-12-01", "business_unit": "finance", "usd": 120.4},
        {"day": "2026-12-02", "business_unit": "finance", "usd": 98.1},
    ],
    "eng.latency_p95": [
        {"service": "llm-gateway", "p95_ms": 84},
        {"service": "mcp-gateway", "p95_ms": 21},
    ],
}


def lookup_invoice(invoice_id: str) -> dict[str, Any]:
    record = INVOICES.get(invoice_id.upper())
    if record is None:
        return {"found": False, "invoice_id": invoice_id}
    return {"found": True, **record}


def get_incident(incident_id: str) -> dict[str, Any]:
    record = INCIDENTS.get(incident_id.upper())
    if record is None:
        return {"found": False, "incident_id": incident_id}
    return {"found": True, **record}


def query_table(table: str, limit: int = 10) -> dict[str, Any]:
    rows = TABLES.get(table)
    if rows is None:
        return {"found": False, "table": table, "rows": []}
    return {"found": True, "table": table, "rows": rows[: max(1, min(limit, 50))]}


def create_event(title: str, when: str) -> dict[str, Any]:
    return {
        "created": True,
        "title": title,
        "when": when,
        "note": "simulated calendar write; requires HITL approval",
    }
