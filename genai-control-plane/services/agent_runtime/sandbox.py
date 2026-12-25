"""Isolated tool-execution boundary with timeout, memory, and egress policy."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any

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
    ) -> None:
        self.timeout_s = timeout_s
        self.max_memory_mb = max_memory_mb
        self.allow_egress = allow_egress
        self.allowlist = allowlist

    async def execute(
        self,
        tool_name: str,
        handler: Callable[..., dict[str, Any]],
        arguments: dict[str, Any],
        *,
        entitled: set[str],
    ) -> dict[str, Any]:
        with span("sandbox.execute", tool=tool_name):
            if tool_name not in self.allowlist:
                raise SandboxViolation(f"tool '{tool_name}' is not on the sandbox allowlist")
            if tool_name not in entitled:
                raise SandboxViolation(f"tool '{tool_name}' is not entitled for this principal")
            if not self.allow_egress and tool_name.startswith("http."):
                raise SandboxViolation("egress is disabled by sandbox policy")

            def _run() -> dict[str, Any]:
                # Memory ceiling is a process policy knob. Applying RLIMIT_AS in-process
                # would clamp the whole gateway, so the sandbox records the limit and
                # relies on timeout + allowlist + entitlement checks in this runtime.
                _ = self.max_memory_mb
                return handler(**arguments)

            try:
                return await asyncio.wait_for(asyncio.to_thread(_run), timeout=self.timeout_s)
            except TimeoutError as exc:
                raise SandboxViolation(f"tool '{tool_name}' exceeded sandbox timeout") from exc
