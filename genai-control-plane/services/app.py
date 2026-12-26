"""Unified FastAPI application for the GenAI control plane."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import Depends, FastAPI, Header, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse, Response, StreamingResponse
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from pydantic import BaseModel, Field

from services.common.config import Settings
from services.common.identity import (
    Principal,
    claims_to_oidc_fields,
    verify_oidc_assertion,
    verify_oidc_jwt,
)
from services.common.metrics import metrics_payload
from services.common.rbac import allowed_models
from services.common.telemetry import recorded_spans
from services.guardrails.pipeline import GuardrailBlocked, inspect_input, inspect_output
from services.guardrails.schema import SchemaValidationError, validate_json_schema
from services.llm_gateway.schemas import ChatCompletionRequest
from services.mcp_gateway.jsonrpc import PARSE_ERROR, handle_rpc, rpc_error
from services.platform import Platform, get_platform, reset_platform


class OidcIssueRequest(BaseModel):
    subject: str | None = None
    groups: list[str] | None = None
    business_unit: str | None = None
    key: str
    assertion: str | None = None
    token: str | None = None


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
    prompt_id: str | None = None
    prompt_version: str | None = None


class ApprovalDecision(BaseModel):
    approve: bool
    decided_by: str | None = None


def _platform(request: Request) -> Platform:
    platform = getattr(request.app.state, "platform", None)
    return platform if platform is not None else get_platform()


def create_app(
    settings: Settings | None = None,
    platform: Platform | None = None,
) -> FastAPI:
    application = FastAPI(title="Enterprise GenAI Control Plane", version="1.0.0")
    FastAPIInstrumentor.instrument_app(application)
    application.state.platform = platform or (
        Platform(settings) if settings is not None else get_platform()
    )

    def current_principal(
        request: Request,
        authorization: str | None = Header(default=None),
    ) -> Principal:
        try:
            return _platform(request).identity.authenticate_key(authorization)
        except PermissionError as exc:
            raise HTTPException(status_code=401, detail=str(exc)) from exc

    @application.get("/health")
    @application.get("/healthz")
    def health() -> dict[str, str]:
        return {"status": "ok", "service": "genai-control-plane"}

    @application.get("/readyz")
    def readyz(request: Request) -> JSONResponse:
        ready, checks = _platform(request).readiness()
        payload = {
            "status": "ok" if ready else "not_ready",
            "service": "genai-control-plane",
            "checks": checks,
        }
        return JSONResponse(status_code=200 if ready else 503, content=payload)

    @application.get("/metrics")
    def metrics() -> Response:
        payload, content_type = metrics_payload()
        return Response(content=payload, media_type=content_type)

    @application.get("/v1/models")
    def list_models(
        request: Request,
        principal: Principal = Depends(current_principal),
    ) -> dict[str, Any]:
        platform = _platform(request)
        models = sorted(allowed_models(platform.policy, principal))
        return {"object": "list", "data": [{"id": model, "object": "model"} for model in models]}

    @application.post("/v1/keys/from-oidc")
    def issue_from_oidc(
        body: OidcIssueRequest,
        request: Request,
        principal: Principal = Depends(current_principal),
    ) -> dict[str, Any]:
        platform = _platform(request)
        if "platform-admin" not in principal.groups:
            raise HTTPException(status_code=403, detail="OIDC key issuance requires platform-admin")
        try:
            settings = platform.settings
            if settings.oidc_jwks_url:
                if not body.token:
                    raise PermissionError("OIDC JWT is required when GCP_OIDC_JWKS_URL is set")
                if not settings.oidc_issuer or not settings.oidc_audience:
                    raise PermissionError("GCP_OIDC_ISSUER and GCP_OIDC_AUDIENCE are required")
                claims = verify_oidc_jwt(
                    body.token,
                    jwks_url=settings.oidc_jwks_url,
                    issuer=settings.oidc_issuer,
                    audience=settings.oidc_audience,
                )
                subject, groups, business_unit = claims_to_oidc_fields(claims)
            else:
                if (
                    not body.assertion
                    or not body.subject
                    or not body.groups
                    or not body.business_unit
                ):
                    raise PermissionError(
                        "HMAC OIDC assertion requires subject, groups, and business_unit"
                    )
                verify_oidc_assertion(
                    settings.oidc_hmac_secret,
                    body.assertion,
                    body.subject,
                    body.groups,
                    body.business_unit,
                )
                subject, groups, business_unit = body.subject, body.groups, body.business_unit
            mapped = platform.identity.principal_from_oidc(subject, groups, business_unit)
            issued = platform.identity.issue_virtual_key(mapped, body.key)
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        return {
            "key": issued.key_id,
            "subject": issued.subject,
            "groups": list(issued.groups),
            "business_unit": issued.business_unit,
        }

    @application.post("/v1/chat/completions")
    async def chat_completions(
        body: ChatCompletionRequest,
        request: Request,
        principal: Principal = Depends(current_principal),
    ):
        platform = _platform(request)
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

    @application.websocket("/v1/chat/completions/ws")
    async def chat_ws(websocket: WebSocket) -> None:
        await websocket.accept()
        platform = getattr(websocket.app.state, "platform", None) or get_platform()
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

    @application.get("/v1/usage")
    def usage(
        request: Request,
        principal: Principal = Depends(current_principal),
    ) -> dict[str, Any]:
        platform = _platform(request)
        if "platform-admin" not in principal.groups:
            snapshot = platform.ledger.snapshot()
            return {principal.business_unit: snapshot.get(principal.business_unit, {})}
        return platform.ledger.snapshot()

    @application.post("/v1/guardrails/check")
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

    @application.post("/v1/guardrails/validate-json")
    def validate_json(payload: dict[str, Any]) -> dict[str, Any]:
        try:
            data = validate_json_schema(payload.get("data"), payload.get("schema") or {})
            return {"valid": True, "data": data}
        except SchemaValidationError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @application.get("/mcp/tools")
    def mcp_list(
        request: Request,
        principal: Principal = Depends(current_principal),
    ) -> dict[str, Any]:
        return {"tools": _platform(request).mcp.list_tools(principal)}

    @application.post("/mcp/tools/call")
    def mcp_call(
        body: ToolCallRequest,
        request: Request,
        principal: Principal = Depends(current_principal),
    ) -> dict[str, Any]:
        platform = _platform(request)
        request_id = str(uuid.uuid4())
        try:
            if body.name == "rag.search":
                platform.mcp.limiter.check(f"mcp:{principal.key_id}", 1000)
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

    @application.post("/mcp/rpc")
    async def mcp_rpc(
        request: Request,
        principal: Principal = Depends(current_principal),
    ) -> JSONResponse:
        platform = _platform(request)
        try:
            request_body = await request.json()
        except Exception:
            return JSONResponse(rpc_error(None, PARSE_ERROR, "Parse error"))
        payload = handle_rpc(
            request_body,
            principal=principal,
            mcp=platform.mcp,
            rag_search=platform.rag.retrieve,
        )
        return JSONResponse(payload)

    @application.get("/mcp/audit")
    def mcp_audit(
        request: Request,
        principal: Principal = Depends(current_principal),
    ) -> dict[str, Any]:
        if "platform-admin" not in principal.groups:
            raise HTTPException(status_code=403, detail="audit log requires platform-admin")
        return {"records": _platform(request).audit.list()}

    @application.post("/v1/rag/query")
    def rag_query(
        body: RagQuery,
        request: Request,
        principal: Principal = Depends(current_principal),
    ) -> dict[str, Any]:
        platform = _platform(request)
        hits = platform.rag.retrieve(body.query, principal, platform.policy, k=body.k)
        return {"hits": hits}

    @application.post("/v1/agents/run")
    async def agent_run(
        body: AgentRunRequest,
        request: Request,
        principal: Principal = Depends(current_principal),
    ) -> dict[str, Any]:
        platform = _platform(request)
        try:
            return await platform.agent.run(
                body.query,
                principal,
                body.model,
                prompt_id=body.prompt_id,
                prompt_version=body.prompt_version,
            )
        except GuardrailBlocked as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except KeyError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @application.get("/v1/agents/approvals")
    def list_approvals(
        request: Request,
        principal: Principal = Depends(current_principal),
    ) -> dict[str, Any]:
        groups = set(principal.groups)
        if "platform-admin" not in groups and "reviewer" not in groups:
            raise HTTPException(status_code=403, detail="listing approvals requires reviewer role")
        items = []
        for item in _platform(request).hitl.list_all():
            items.append(
                {
                    "approval_id": item.approval_id,
                    "subject": item.subject,
                    "key_id": item.key_id,
                    "tool": item.tool,
                    "arguments": item.arguments,
                    "status": item.status,
                    "created_at": item.created_at,
                    "decided_by": item.decided_by,
                }
            )
        return {"approvals": items}

    @application.post("/v1/agents/approvals/{approval_id}")
    async def agent_approve(
        approval_id: str,
        body: ApprovalDecision,
        request: Request,
        principal: Principal = Depends(current_principal),
    ) -> dict[str, Any]:
        try:
            return await _platform(request).agent.resume_after_approval(
                approval_id, body.approve, principal
            )
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except (KeyError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @application.get("/v1/prompts")
    def list_prompts(
        request: Request,
        principal: Principal = Depends(current_principal),
    ) -> dict[str, Any]:
        from evals.registry import load_prompts

        platform = _platform(request)
        return {
            "prompts": [
                {
                    "id": item.get("id"),
                    "version": item.get("version"),
                    "status": item.get("status"),
                    "rollback_to": item.get("rollback_to"),
                }
                for item in load_prompts(platform.settings.prompts_dir)
            ]
        }

    @application.get("/v1/traces")
    def traces(
        principal: Principal = Depends(current_principal),
    ) -> dict[str, Any]:
        if "platform-admin" not in principal.groups:
            raise HTTPException(status_code=403, detail="traces require platform-admin")
        return {"spans": recorded_spans()[-100:]}

    @application.post("/internal/reset")
    def internal_reset(
        request: Request,
        principal: Principal = Depends(current_principal),
    ) -> dict[str, str]:
        if "platform-admin" not in principal.groups:
            raise HTTPException(status_code=403, detail="reset requires platform-admin")
        reset_platform()
        request.app.state.platform = get_platform()
        return {"status": "reset"}

    return application


app = create_app()
