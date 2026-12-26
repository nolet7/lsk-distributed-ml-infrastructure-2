"""Synthetic staging data must remain free of real PII."""

from __future__ import annotations

from sandbox.cli import main
from sandbox.generator import generate_dataset
from sandbox.pii import scan_for_pii
from sre.dora import compute_dora


def test_generated_dataset_has_no_pii() -> None:
    dataset = generate_dataset(tickets=10, invoices=7, documents=6)
    assert dataset["tickets"]
    assert dataset["invoices"]
    assert dataset["documents"]
    findings = scan_for_pii(dataset)
    assert findings == []
    blob = str(dataset)
    assert "@staging.example.test" in blob or "@sandbox.example.test" in blob
    assert "synthetic" in blob.lower()


def test_pii_scanner_flags_real_identifiers() -> None:
    findings = scan_for_pii(
        {
            "email": "jane.doe@company.com",
            "ssn": "123-45-6789",
            "phone": "212-867-5309",
            "note": "card 4111 1111 1111 1111",
        }
    )
    types = {item["type"] for item in findings}
    assert "email" in types
    assert "ssn" in types
    assert "phone" in types
    assert "payment_card" in types


def test_cli_verify_clean(tmp_path) -> None:
    output = tmp_path / "sandbox.json"
    args = ["--output", str(output), "--tickets", "3", "--invoices", "2", "--documents", "2"]
    assert main(args) == 0
    assert main(["--verify-only", str(output)]) == 0


def test_dora_tracker_uses_recorded_events_only() -> None:
    report = compute_dora(
        [
            {
                "type": "deployment",
                "timestamp": "2026-01-01T00:00:00Z",
                "committed_at": "2025-12-31T20:00:00Z",
                "failed": False,
            },
            {
                "type": "deployment",
                "timestamp": "2026-01-02T00:00:00Z",
                "committed_at": "2026-01-01T18:00:00Z",
                "failed": True,
            },
            {
                "type": "incident",
                "started_at": "2026-01-02T01:00:00Z",
                "resolved_at": "2026-01-02T03:00:00Z",
            },
        ]
    )
    assert report.sample_sizes["deployments"] == 2
    assert report.change_failure_rate == 0.5
    assert report.lead_time_hours == 5.0
    assert report.mttr_hours == 2.0
    streamed = compute_dora(
        iter(
            [
                {
                    "type": "deployment",
                    "timestamp": "2026-01-01T00:00:00Z",
                    "committed_at": "2025-12-31T20:00:00Z",
                    "failed": False,
                },
                {
                    "type": "incident",
                    "started_at": "2026-01-02T01:00:00Z",
                    "resolved_at": "2026-01-02T03:00:00Z",
                },
            ]
        )
    )
    assert streamed.sample_sizes["incidents"] == 1
    assert streamed.mttr_hours == 2.0
