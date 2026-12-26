"""Child-process entrypoint for isolated MCP tool execution."""

from __future__ import annotations

import json
import sys
from typing import Any

from services.mcp_gateway.registry import default_registry


def apply_limits(cpu_s: int, memory_mb: int) -> None:
    try:
        import resource
    except ImportError:  # pragma: no cover
        return
    cpu = max(1, int(cpu_s))
    memory = max(16, int(memory_mb)) * 1024 * 1024
    resource.setrlimit(resource.RLIMIT_CPU, (cpu, cpu))
    try:
        resource.setrlimit(resource.RLIMIT_AS, (memory, memory))
    except (ValueError, OSError):
        # Some environments reject RLIMIT_AS; timeout still applies.
        return


def run_tool(tool_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    registry = default_registry()
    return registry.invoke(tool_name, arguments)


def main() -> None:
    raw = sys.stdin.read()
    if not raw:
        import os

        raw = os.environ.get("SANDBOX_PAYLOAD") or "{}"
    payload = json.loads(raw or "{}")
    apply_limits(int(payload.get("cpu_s") or 5), int(payload.get("memory_mb") or 256))
    result = run_tool(str(payload["tool"]), dict(payload.get("arguments") or {}))
    sys.stdout.write(json.dumps(result))


if __name__ == "__main__":
    main()
