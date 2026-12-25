"""Unified FastAPI application for the GenAI control plane."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import Depends, FastAPI, Header, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse, Response, StreamingResponse
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from pydantic import BaseModel, Field

from services.common.identity import Principal, verify_oidc_assertion
from services.common.metrics import metrics_payload
from services.common.rbac import allowed_models
from services.common.telemetry import recorded_spans
from services.guardrails.pipeline import GuardrailBlocked, inspect_input, inspect_output
from services.guardrails.schema import SchemaValidationError, validate_json_schema
from services.llm_gateway.schemas import ChatCompletionRequest
from services.platform import get_platform, reset_platform

app = FastAPI(title="Enterprise GenAI Control Plane", version="1.0.0")
FastAPIInstrumentor.instrument_app(app)


def current_principal(authorization: str | None = Header(default=None)) -> Principal:
    platform = get_platform()
    try:
        return platform.identity.authenticate_key(authorization)
    except PermissionError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc


class OidcIssueRequest(BaseModel):
    subject: str
    groups: list[str]
    business_unit: str
    key: str
    assertion: str


class GuardrailRequest(BaseModel):
    text: str
    schema_: dict[str, Any] | None = Field(default=None, alias="schema")


class ToolCallRequest(BaseModel):
    name: str
    arguments: dict[str, Any] = Field(default_factory=dict)
    approval_id: str | None = None


class RagQuery(BaseModel):
    query: str
    k: int = 3


class AgentRunRequest(BaseModel):
    query: str
    model: str = "mock-chat"


class ApprovalDecision(BaseModel):
    approve: bool
    decided_by: str = "human-reviewer"


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "service": "genai-control-plane"}


@app.get("/metrics")
def metrics() -> Response:
    payload, content_type = metrics_payload()
    return Response(content=payload, media_type=content_type)


@app.get("/v1/models")
def list_models(principal: Principal = Depends(current_principal)) -> dict[str, Any]:
    platform = get_platform()
    models = sorted(allowed_models(platform.policy, principal))
    return {"object": "list", "data": [{"id": model, "object": "model"} for model in models]}


@app.post("/v1/keys/from-oidc")
def issue_from_oidc(
    body: OidcIssueRequest,
    principal: Principal = Depends(current_principal),
) -> dict[str, Any]:
    platform = get_platform()
    if "platform-admin" not in principal.groups:
        raise HTTPException(status_code=403, detail="OIDC key issuance requires platform-admin")
    try:
        verify_oidc_assertion(
            platform.settings.oidc_hmac_secret,
            body.assertion,
            body.subject,
            body.groups,
            body.business_unit,
        )
        mapped = platform.identity.principal_from_oidc(
            body.subject, body.groups, body.business_unit
        )
        issued = platform.identity.issue_virtual_key(mapped, body.key)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    return {
        "key": issued.key_id,
        "subject": issued.subject,
        "groups": list(issued.groups),
        "business_unit": issued.business_unit,
    }


@app.post("/v1/chat/completions")
async def chat_completions(
    body: ChatCompletionRequest,
    principal: Principal = Depends(current_principal),
):
    platform = get_platform()
    try:
        if body.stream:
            generator = platform.llm.stream(principal, body)
            return StreamingResponse(generator, media_type="text/event-stream")
        result = await platform.llm.complete(principal, body)
        return JSONResponse(result.model_dump())
    except GuardrailBlocked as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.websocket("/v1/chat/completions/ws")
async def chat_ws(websocket: WebSocket) -> None:
    await websocket.accept()
    platform = get_platform()
    try:
        raw = await websocket.receive_json()
        principal = platform.identity.authenticate_key(raw.get("api_key"))
        request = ChatCompletionRequest.model_validate(raw.get("request") or raw)
        async for event in platform.llm.stream(principal, request):
            await websocket.send_text(event)
        await websocket.close()
    except WebSocketDisconnect:
        return
    except Exception as exc:  # noqa: BLE001
        await websocket.send_json({"error": str(exc)})
        await websocket.close()


@app.get("/v1/usage")
def usage(principal: Principal = Depends(current_principal)) -> dict[str, Any]:
    platform = get_platform()
    if "platform-admin" not in principal.groups:
        snapshot = platform.ledger.snapshot()
        return {principal.business_unit: snapshot.get(principal.business_unit, {})}
    return platform.ledger.snapshot()


@app.post("/v1/guardrails/check")
def guardrails_check(body: GuardrailRequest) -> dict[str, Any]:
    try:
        decision = inspect_input(body.text)
        output = inspect_output(decision.text, schema=body.schema_)
        return {
            "allowed": True,
            "text": output.text,
            "redactions": decision.redactions + output.redactions,
        }
    except GuardrailBlocked as exc:
        return {"allowed": False, "reason": str(exc)}


@app.post("/v1/guardrails/validate-json")
def validate_json(payload: dict[str, Any]) -> dict[str, Any]:
    try:
        data = validate_json_schema(payload.get("data"), payload.get("schema") or {})
        return {"valid": True, "data": data}
    except SchemaValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/mcp/tools")
def mcp_list(principal: Principal = Depends(current_principal)) -> dict[str, Any]:
    platform = get_platform()
    return {"tools": platform.mcp.list_tools(principal)}


@app.post("/mcp/tools/call")
def mcp_call(
    body: ToolCallRequest,
    principal: Principal = Depends(current_principal),
) -> dict[str, Any]:
    platform = get_platform()
    request_id = str(uuid.uuid4())
    try:
        if body.name == "rag.search":
            platform.mcp.limiter.check(
                f"mcp:{principal.key_id}",
                1000,
            )
            from services.common.rbac import require_tool

            require_tool(platform.policy, principal, "rag.search")
            hits = platform.rag.retrieve(
                str(body.arguments.get("query", "")),
                principal,
                platform.policy,
                k=int(body.arguments.get("k") or 3),
            )
            return {"tool": "rag.search", "result": {"hits": hits}}
        return platform.mcp.call(
            principal,
            body.name,
            body.arguments,
            request_id,
            approval_id=body.approval_id,
        )
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except (KeyError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/mcp/audit")
def mcp_audit(principal: Principal = Depends(current_principal)) -> dict[str, Any]:
    if "platform-admin" not in principal.groups:
        raise HTTPException(status_code=403, detail="audit log requires platform-admin")
    return {"records": get_platform().audit.list()}


@app.post("/v1/rag/query")
def rag_query(
    body: RagQuery,
    principal: Principal = Depends(current_principal),
) -> dict[str, Any]:
    platform = get_platform()
    hits = platform.rag.retrieve(body.query, principal, platform.policy, k=body.k)
    return {"hits": hits}


@app.post("/v1/agents/run")
async def agent_run(
    body: AgentRunRequest,
    principal: Principal = Depends(current_principal),
) -> dict[str, Any]:
    platform = get_platform()
    try:
        return await platform.agent.run(body.query, principal, body.model)
    except GuardrailBlocked as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc


@app.post("/v1/agents/approvals/{approval_id}")
async def agent_approve(
    approval_id: str,
    body: ApprovalDecision,
    principal: Principal = Depends(current_principal),
) -> dict[str, Any]:
    platform = get_platform()
    try:
        return await platform.agent.resume_after_approval(
            approval_id, body.decided_by, body.approve, principal
        )
    except (KeyError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/v1/traces")
def traces(principal: Principal = Depends(current_principal)) -> dict[str, Any]:
    if "platform-admin" not in principal.groups:
        raise HTTPException(status_code=403, detail="traces require platform-admin")
    return {"spans": recorded_spans()[-100:]}


@app.post("/internal/reset")
def internal_reset(principal: Principal = Depends(current_principal)) -> dict[str, str]:
    if "platform-admin" not in principal.groups:
        raise HTTPException(status_code=403, detail="reset requires platform-admin")
    reset_platform()
    return {"status": "reset"}


def create_app() -> FastAPI:
    return app
