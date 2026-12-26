"""Isolated tool-execution boundary with timeout, memory, and egress policy."""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
from collections.abc import Callable
from typing import Any

from services.common.config import ROOT
from services.common.telemetry import span


class SandboxViolation(PermissionError):
    """Raised when a tool call violates isolation policy."""


class ToolSandbox:
    def __init__(
        self,
        *,
        timeout_s: float,
        max_memory_mb: int,
        allow_egress: bool,
        allowlist: set[str],
        mode: str = "subprocess",
        k8s_client: Any | None = None,
    ) -> None:
        if mode not in {"subprocess", "k8s_job", "in_process"}:
            raise ValueError(f"unsupported sandbox mode '{mode}'")
        self.timeout_s = timeout_s
        self.max_memory_mb = max_memory_mb
        self.allow_egress = allow_egress
        self.allowlist = allowlist
        self.mode = mode
        self.k8s_client = k8s_client

    async def execute(
        self,
        tool_name: str,
        handler: Callable[..., dict[str, Any]],
        arguments: dict[str, Any],
        *,
        entitled: set[str],
    ) -> dict[str, Any]:
        with span("sandbox.execute", tool=tool_name, mode=self.mode):
            if tool_name not in self.allowlist:
                raise SandboxViolation(f"tool '{tool_name}' is not on the sandbox allowlist")
            if tool_name not in entitled:
                raise SandboxViolation(f"tool '{tool_name}' is not entitled for this principal")
            if not self.allow_egress and tool_name.startswith("http."):
                raise SandboxViolation("egress is disabled by sandbox policy")

            try:
                if self.mode == "in_process" or tool_name == "rag.search":
                    return await asyncio.wait_for(
                        asyncio.to_thread(lambda: handler(**arguments)),
                        timeout=self.timeout_s,
                    )
                if self.mode == "k8s_job":
                    return await asyncio.wait_for(
                        asyncio.to_thread(self._run_k8s_job, tool_name, arguments),
                        timeout=self.timeout_s,
                    )
                return await asyncio.wait_for(
                    asyncio.to_thread(self._run_subprocess, tool_name, arguments),
                    timeout=self.timeout_s,
                )
            except TimeoutError as exc:
                raise SandboxViolation(f"tool '{tool_name}' exceeded sandbox timeout") from exc

    def _run_subprocess(self, tool_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        payload = {
            "tool": tool_name,
            "arguments": arguments,
            "cpu_s": max(1, int(self.timeout_s)),
            "memory_mb": self.max_memory_mb,
        }
        try:
            env = os.environ.copy()
            env["PYTHONPATH"] = os.pathsep.join(
                [str(ROOT), env.get("PYTHONPATH", "")]
            ).rstrip(os.pathsep)
            completed = subprocess.run(
                [sys.executable, "-m", "services.agent_runtime.sandbox_worker"],
                input=json.dumps(payload),
                capture_output=True,
                text=True,
                timeout=self.timeout_s,
                check=False,
                cwd=str(ROOT),
                env=env,
            )
        except subprocess.TimeoutExpired as exc:
            raise SandboxViolation(f"tool '{tool_name}' exceeded sandbox timeout") from exc
        if completed.returncode != 0:
            detail = (completed.stderr or completed.stdout or "sandbox worker failed").strip()
            raise SandboxViolation(f"tool '{tool_name}' failed in subprocess sandbox: {detail}")
        try:
            result = json.loads(completed.stdout)
        except json.JSONDecodeError as exc:
            raise SandboxViolation("sandbox worker returned invalid JSON") from exc
        if not isinstance(result, dict):
            raise SandboxViolation("sandbox worker returned a non-object result")
        return result

    def job_manifest(
        self, tool_name: str, arguments: dict[str, Any], job_name: str
    ) -> dict[str, Any]:
        payload = json.dumps(
            {
                "tool": tool_name,
                "arguments": arguments,
                "cpu_s": max(1, int(self.timeout_s)),
                "memory_mb": self.max_memory_mb,
            }
        )
        return {
            "apiVersion": "batch/v1",
            "kind": "Job",
            "metadata": {"name": job_name},
            "spec": {
                "backoffLimit": 0,
                "ttlSecondsAfterFinished": 60,
                "template": {
                    "spec": {
                        "restartPolicy": "Never",
                        "automountServiceAccountToken": False,
                        "securityContext": {
                            "runAsNonRoot": True,
                            "runAsUser": 10001,
                            "runAsGroup": 10001,
                        },
                        "containers": [
                            {
                                "name": "tool",
                                "image": "genai-control-plane/control-plane:1.0.0",
                                "command": [
                                    "python",
                                    "-m",
                                    "services.agent_runtime.sandbox_worker",
                                ],
                                "stdin": False,
                                "env": [{"name": "SANDBOX_PAYLOAD", "value": payload}],
                                "resources": {
                                    "limits": {
                                        "cpu": "500m",
                                        "memory": f"{self.max_memory_mb}Mi",
                                    }
                                },
                                "securityContext": {
                                    "allowPrivilegeEscalation": False,
                                    "readOnlyRootFilesystem": True,
                                    "capabilities": {"drop": ["ALL"]},
                                },
                            }
                        ],
                    }
                },
            },
        }

    def _run_k8s_job(self, tool_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        if self.k8s_client is None:
            raise SandboxViolation("k8s_job sandbox requires an injected Kubernetes client")
        job_name = f"sandbox-{tool_name.replace('.', '-')}"[:63]
        manifest = self.job_manifest(tool_name, arguments, job_name)
        self.k8s_client.create_job(manifest)
        result = self.k8s_client.wait_for_result(job_name, timeout_s=self.timeout_s)
        if not isinstance(result, dict):
            raise SandboxViolation("k8s job sandbox returned a non-object result")
        return result
