"""Deterministic synthetic enterprise datasets with reserved identifiers only."""

from __future__ import annotations

import hashlib
from typing import Any

FIRST_NAMES = ("Alex", "Blair", "Casey", "Drew", "Eden", "Finley", "Gray", "Harper")
LAST_NAMES = ("Rivera", "Nguyen", "Patel", "Brooks", "Singh", "Khan", "Ibrahim", "Costa")
DEPARTMENTS = ("finance", "hr", "support", "platform", "legal")
TICKET_TOPICS = (
    "VPN latency on the staging cluster",
    "Invoice export job retry",
    "Password reset for sandbox tenant",
    "Canary rollout pause request",
    "Synthetic document ingestion lag",
)
VENDORS = (
    "Northwind Sandbox LLC",
    "Contoso Staging Co",
    "Fabrikam Example Ltd",
    "Adventure Works Test",
)


def _pick(seed: str, options: tuple[str, ...]) -> str:
    digest = hashlib.sha256(seed.encode()).hexdigest()
    return options[int(digest[:8], 16) % len(options)]


def _person(index: int) -> dict[str, str]:
    first = FIRST_NAMES[index % len(FIRST_NAMES)]
    last = LAST_NAMES[(index * 3) % len(LAST_NAMES)]
    handle = f"{first}.{last}.{index:04d}".lower()
    return {
        "display_name": f"{first} {last} (synthetic)",
        "email": f"{handle}@staging.example.test",
        "phone": f"201-555-{index % 100:04d}",
        "employee_id": f"SYN-EMP-{index:04d}",
    }


def generate_tickets(count: int = 8) -> list[dict[str, Any]]:
    tickets: list[dict[str, Any]] = []
    for index in range(count):
        person = _person(index)
        tickets.append(
            {
                "id": f"TCK-SYN-{index:04d}",
                "department": DEPARTMENTS[index % len(DEPARTMENTS)],
                "status": "open" if index % 2 == 0 else "closed",
                "requester": person,
                "subject": _pick(f"ticket-{index}", TICKET_TOPICS),
                "body": (
                    f"Synthetic staging ticket {index} for {person['display_name']}. "
                    f"Contact {person['email']} or {person['phone']}."
                ),
            }
        )
    return tickets


def generate_invoices(count: int = 6) -> list[dict[str, Any]]:
    invoices: list[dict[str, Any]] = []
    for index in range(count):
        vendor = VENDORS[index % len(VENDORS)]
        invoices.append(
            {
                "id": f"INV-SYN-{1000 + index}",
                "vendor": vendor,
                "amount_usd": round(125.5 + (index * 17.25), 2),
                "currency": "USD",
                "billing_email": f"ap-{index:03d}@sandbox.example.test",
                "billing_phone": f"201-555-02{index:02d}",
                "memo": f"Synthetic staging invoice for {vendor}. No real customer data.",
            }
        )
    return invoices


def generate_documents(count: int = 5) -> list[dict[str, Any]]:
    documents: list[dict[str, Any]] = []
    for index in range(count):
        person = _person(index + 20)
        documents.append(
            {
                "id": f"DOC-SYN-{index:04d}",
                "title": f"Staging runbook excerpt {index}",
                "classification": "internal-synthetic",
                "owner": person,
                "body": (
                    f"This document is generated for staging only. Owner {person['email']}. "
                    "It contains no production customer records."
                ),
            }
        )
    return documents


def generate_dataset(
    *,
    tickets: int = 8,
    invoices: int = 6,
    documents: int = 5,
) -> dict[str, Any]:
    return {
        "environment": "staging",
        "pii_policy": "reserved-identifiers-only",
        "tickets": generate_tickets(tickets),
        "invoices": generate_invoices(invoices),
        "documents": generate_documents(documents),
    }
