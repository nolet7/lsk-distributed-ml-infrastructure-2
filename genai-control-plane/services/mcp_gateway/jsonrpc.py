"""MCP JSON-RPC 2.0 transport for initialize, tools/list, and tools/call."""

from __future__ import annotations

import uuid
from typing import Any

from services.common.identity import Principal
from services.mcp_gateway.service import McpGateway

PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
INTERNAL_ERROR = -32603
FORBIDDEN = -32003

PROTOCOL_VERSION = "2024-11-05"
SERVER_INFO = {"name": "genai-control-plane-mcp", "version": "1.0.0"}


def rpc_error(request_id: Any, code: int, message: str, data: Any = None) -> dict[str, Any]:
    error: dict[str, Any] = {"code": code, "message": message}
    if data is not None:
        error["data"] = data
    return {"jsonrpc": "2.0", "id": request_id, "error": error}


def rpc_result(request_id: Any, result: Any) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": request_id, "result": result}


def handle_rpc(
    payload: Any,
    *,
    principal: Principal,
    mcp: McpGateway,
    rag_search: Any,
) -> dict[str, Any]:
    if not isinstance(payload, dict):
        return rpc_error(None, INVALID_REQUEST, "Invalid Request")
    request_id = payload.get("id")
    if payload.get("jsonrpc") != "2.0" or "method" not in payload:
        return rpc_error(request_id, INVALID_REQUEST, "Invalid Request")
    method = payload.get("method")
    params = payload.get("params") or {}
    if params is None:
        params = {}
    if not isinstance(method, str):
        return rpc_error(request_id, INVALID_REQUEST, "Invalid Request")
    if not isinstance(params, dict):
        return rpc_error(request_id, INVALID_PARAMS, "Invalid params")

    try:
        if method == "initialize":
            return rpc_result(
                request_id,
                {
                    "protocolVersion": params.get("protocolVersion") or PROTOCOL_VERSION,
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": SERVER_INFO,
                },
            )
        if method == "tools/list":
            tools = []
            for item in mcp.list_tools(principal):
                tools.append(
                    {
                        "name": item["name"],
                        "description": item["description"],
                        "inputSchema": item["inputSchema"],
                    }
                )
            return rpc_result(request_id, {"tools": tools})
        if method == "tools/call":
            name = params.get("name")
            arguments = params.get("arguments") or {}
            if not isinstance(name, str) or not name:
                return rpc_error(request_id, INVALID_PARAMS, "Invalid params: name is required")
            if not isinstance(arguments, dict):
                return rpc_error(
                    request_id,
                    INVALID_PARAMS,
                    "Invalid params: arguments must be an object",
                )
            meta = params.get("_meta") or {}
            approval_id = params.get("approval_id") or meta.get("approval_id")
            request_id_str = str(uuid.uuid4())
            if name == "rag.search":
                from services.common.rbac import require_tool

                mcp.limiter.check(f"mcp:{principal.key_id}", 1000)
                require_tool(mcp.policy, principal, "rag.search")
                hits = rag_search(
                    str(arguments.get("query", "")),
                    principal,
                    mcp.policy,
                    k=int(arguments.get("k") or 3),
                )
                result = {"tool": "rag.search", "result": {"hits": hits}}
            else:
                result = mcp.call(
                    principal,
                    name,
                    arguments,
                    request_id_str,
                    approval_id=approval_id,
                )
            return rpc_result(
                request_id,
                {
                    "content": [{"type": "text", "text": str(result.get("result"))}],
                    "structuredContent": result,
                    "isError": False,
                },
            )
        if method in {"notifications/initialized", "ping"}:
            if request_id is None:
                return {"jsonrpc": "2.0", "result": {}}
            return rpc_result(request_id, {})
        return rpc_error(request_id, METHOD_NOT_FOUND, f"Method not found: {method}")
    except PermissionError as exc:
        return rpc_error(request_id, FORBIDDEN, str(exc))
    except (KeyError, ValueError, TypeError) as exc:
        return rpc_error(request_id, INVALID_PARAMS, str(exc))
    except Exception as exc:  # noqa: BLE001
        return rpc_error(request_id, INTERNAL_ERROR, str(exc))
