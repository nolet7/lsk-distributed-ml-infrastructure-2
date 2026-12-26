from __future__ import annotations

import time

import pytest
from services.agent_runtime.sandbox import SandboxViolation, ToolSandbox


class _FakeK8s:
    def __init__(self) -> None:
        self.jobs: list[dict] = []

    def create_job(self, manifest: dict) -> None:
        self.jobs.append(manifest)

    def wait_for_result(self, job_name: str, timeout_s: float) -> dict:
        del timeout_s
        assert job_name
        return {"invoice_id": "INV-1001", "vendor": "Northwind Supplies"}


@pytest.mark.asyncio
async def test_subprocess_sandbox_runs_tool() -> None:
    sandbox = ToolSandbox(
        timeout_s=5,
        max_memory_mb=256,
        allow_egress=False,
        allowlist={"erp.lookup_invoice"},
        mode="subprocess",
    )
    result = await sandbox.execute(
        "erp.lookup_invoice",
        lambda **kwargs: {"unexpected": True},
        {"invoice_id": "INV-1001"},
        entitled={"erp.lookup_invoice"},
    )
    assert result["invoice_id"] == "INV-1001"
    assert result["vendor"] == "Northwind Supplies"


@pytest.mark.asyncio
async def test_subprocess_timeout_is_enforced() -> None:
    sandbox = ToolSandbox(
        timeout_s=0.2,
        max_memory_mb=256,
        allow_egress=False,
        allowlist={"erp.lookup_invoice"},
        mode="in_process",
    )

    def _slow(**kwargs):
        time.sleep(1)
        return kwargs

    with pytest.raises(SandboxViolation, match="timeout"):
        await sandbox.execute(
            "erp.lookup_invoice",
            _slow,
            {"invoice_id": "INV-1001"},
            entitled={"erp.lookup_invoice"},
        )


@pytest.mark.asyncio
async def test_k8s_job_sandbox_uses_isolated_manifest() -> None:
    client = _FakeK8s()
    sandbox = ToolSandbox(
        timeout_s=2,
        max_memory_mb=128,
        allow_egress=False,
        allowlist={"erp.lookup_invoice"},
        mode="k8s_job",
        k8s_client=client,
    )
    result = await sandbox.execute(
        "erp.lookup_invoice",
        lambda **kwargs: kwargs,
        {"invoice_id": "INV-1001"},
        entitled={"erp.lookup_invoice"},
    )
    assert result["vendor"] == "Northwind Supplies"
    manifest = client.jobs[0]
    spec = manifest["spec"]["template"]["spec"]
    assert spec["automountServiceAccountToken"] is False
    assert spec["securityContext"]["runAsNonRoot"] is True
    container = spec["containers"][0]
    assert container["securityContext"]["allowPrivilegeEscalation"] is False
    assert container["resources"]["limits"]["memory"] == "128Mi"
