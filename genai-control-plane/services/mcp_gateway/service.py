"""Governed MCP tool listing and invocation."""

from __future__ import annotations

import time
from typing import Any

from services.common.identity import Principal
from services.common.metrics import MCP_CALLS
from services.common.rate_limit import SlidingWindowRateLimiter
from services.common.rbac import allowed_tools, effective_rpm, require_tool
from services.common.telemetry import span
from services.guardrails.pii import redact_pii
from services.mcp_gateway.audit import AuditLog, new_record
from services.mcp_gateway.registry import ToolRegistry


class McpGateway:
    def __init__(
        self,
        registry: ToolRegistry,
        audit: AuditLog,
        limiter: SlidingWindowRateLimiter,
        policy: Any,
    ) -> None:
        self.registry = registry
        self.audit = audit
        self.limiter = limiter
        self.policy = policy

    def list_tools(self, principal: Principal) -> list[dict[str, Any]]:
        with span("mcp.list_tools", subject=principal.subject):
            return self.registry.list_tools(allowed_tools(self.policy, principal))

    def call(
        self,
        principal: Principal,
        tool: str,
        arguments: dict[str, Any],
        request_id: str,
    ) -> dict[str, Any]:
        started = time.perf_counter()
        redacted_args = _redact_args(arguments)
        status = "ok"
        error = None
        result: dict[str, Any] | None = None
        try:
            with span("mcp.tool", tool=tool, subject=principal.subject):
                require_tool(self.policy, principal, tool)
                self.limiter.check(f"mcp:{principal.key_id}", effective_rpm(self.policy, principal))
                spec = self.registry.get(tool)
                self.registry.validate_args(tool, arguments)
                result = spec.handler(**arguments)
                return {"tool": tool, "result": result, "high_impact": spec.high_impact}
        except Exception as exc:
            status = "error"
            error = str(exc)
            raise
        finally:
            latency_ms = (time.perf_counter() - started) * 1000
            MCP_CALLS.labels(tool=tool, status=status).inc()
            self.audit.append(
                new_record(
                    request_id=request_id,
                    subject=principal.subject,
                    groups=principal.groups,
                    tool=tool,
                    redacted_args=redacted_args,
                    status=status,
                    latency_ms=round(latency_ms, 3),
                    error=error,
                )
            )


def _redact_args(arguments: dict[str, Any]) -> dict[str, Any]:
    redacted: dict[str, Any] = {}
    for key, value in arguments.items():
        if isinstance(value, str):
            redacted[key] = redact_pii(value)[0]
        else:
            redacted[key] = value
    return redacted
