"""LangGraph multi-step tool-calling agent with RAG, sandbox, and HITL."""

from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph

from services.agent_runtime.hitl import HitlStore
from services.agent_runtime.rag import PermissionAwareRAG
from services.agent_runtime.sandbox import ToolSandbox
from services.common.identity import Principal
from services.common.rbac import allowed_tools, require_model
from services.common.telemetry import span
from services.guardrails.pipeline import inspect_input
from services.llm_gateway.schemas import ChatCompletionRequest, ChatMessage
from services.llm_gateway.service import LlmGateway
from services.mcp_gateway.service import McpGateway


class AgentState(TypedDict, total=False):
    query: str
    prompt_instructions: str
    principal_key: str
    model: str
    retrieved: list[dict[str, Any]]
    plan: str
    tool_name: str | None
    tool_args: dict[str, Any]
    tool_result: dict[str, Any] | None
    answer: str
    status: str
    approval_id: str | None
    steps: list[str]


class AgentRuntime:
    def __init__(
        self,
        *,
        llm: LlmGateway,
        rag: PermissionAwareRAG,
        mcp: McpGateway,
        sandbox: ToolSandbox,
        hitl: HitlStore,
        policy: Any,
        identity_lookup: Any,
        prompts_dir: Path | None = None,
    ) -> None:
        self.llm = llm
        self.rag = rag
        self.mcp = mcp
        self.sandbox = sandbox
        self.hitl = hitl
        self.policy = policy
        self.identity_lookup = identity_lookup
        self.prompts_dir = prompts_dir
        self.graph = self._build_graph()

    def _principal(self, state: AgentState) -> Principal:
        return self.identity_lookup(state["principal_key"])

    def _build_graph(self):
        graph = StateGraph(AgentState)
        graph.add_node("guard_input", self._guard_input)
        graph.add_node("retrieve", self._retrieve)
        graph.add_node("plan", self._plan)
        graph.add_node("act", self._act)
        graph.add_node("respond", self._respond)
        graph.add_edge(START, "guard_input")
        graph.add_edge("guard_input", "retrieve")
        graph.add_edge("retrieve", "plan")
        graph.add_conditional_edges(
            "plan",
            self._route_after_plan,
            {"act": "act", "respond": "respond"},
        )
        graph.add_edge("act", "respond")
        graph.add_edge("respond", END)
        return graph.compile()

    def _append(self, state: AgentState, step: str) -> list[str]:
        steps = list(state.get("steps") or [])
        steps.append(step)
        return steps

    async def _guard_input(self, state: AgentState) -> AgentState:
        decision = inspect_input(state["query"])
        return {
            **state,
            "query": decision.text,
            "steps": self._append(state, "guard_input"),
            "status": "running",
        }

    async def _retrieve(self, state: AgentState) -> AgentState:
        principal = self._principal(state)
        hits = self.rag.retrieve(state["query"], principal, self.policy, k=3)
        return {**state, "retrieved": hits, "steps": self._append(state, "retrieve")}

    def _deterministic_plan(
        self, query: str, entitled: set[str]
    ) -> tuple[str | None, dict[str, Any]]:
        tool_name = None
        tool_args: dict[str, Any] = {}
        lowered = query.lower()
        if "create event" in lowered and "calendar.create_event" in entitled:
            tool_name = "calendar.create_event"
            tool_args = {"title": "agent-created", "when": "2026-12-26T15:00:00Z"}
        elif "invoice" in lowered and "erp.lookup_invoice" in entitled:
            token = next(
                (part for part in query.replace(",", " ").split() if "-" in part),
                "INV-1001",
            )
            tool_name = "erp.lookup_invoice"
            tool_args = {"invoice_id": token.upper().strip(".")}
        elif "incident" in lowered and "servicenow.get_incident" in entitled:
            token = next(
                (part for part in query.replace(",", " ").split() if "-" in part),
                "INC-2048",
            )
            tool_name = "servicenow.get_incident"
            tool_args = {"incident_id": token.upper().strip(".")}
        elif "table" in lowered and "databricks.query_table" in entitled:
            tool_name = "databricks.query_table"
            tool_args = {"table": "finance.spend_daily", "limit": 5}
        return tool_name, tool_args

    def _uses_mock_planner(self, model: str) -> bool:
        route = self.policy.model_routes.get(model, "")
        return model.startswith("mock-") or route == "mock" or not route

    async def _llm_plan(
        self,
        state: AgentState,
        principal: Principal,
        entitled: set[str],
    ) -> tuple[str | None, dict[str, Any]] | None:
        tools = ", ".join(sorted(entitled)) or "(none)"
        prompt = (
            "Return only JSON with keys tool_name and tool_args. "
            "Use tool_name null when no tool is needed. "
            f"Allowed tools: {tools}. Query: {state['query']}"
        )
        try:
            completion = await self.llm.complete(
                principal,
                ChatCompletionRequest(
                    model=state.get("model") or "mock-chat",
                    messages=[
                        ChatMessage(
                            role="system",
                            content="You are a tool planner. Reply with JSON only.",
                        ),
                        ChatMessage(role="user", content=prompt),
                    ],
                    response_format={"type": "json_object"},
                ),
            )
            raw = completion.choices[0]["message"].get("content") or ""
            parsed = json.loads(raw)
        except Exception:
            return None
        if not isinstance(parsed, dict):
            return None
        tool_name = parsed.get("tool_name")
        tool_args = parsed.get("tool_args") or {}
        if tool_name in {None, "", "null"}:
            return None, {}
        if not isinstance(tool_name, str) or tool_name not in entitled:
            return None
        if not isinstance(tool_args, dict):
            return None
        return tool_name, tool_args

    async def _plan(self, state: AgentState) -> AgentState:
        query = state["query"]
        principal = self._principal(state)
        entitled = allowed_tools(self.policy, principal)
        planned: tuple[str | None, dict[str, Any]] | None = None
        model = state.get("model") or "mock-chat"
        if not self._uses_mock_planner(model):
            planned = await self._llm_plan(state, principal, entitled)
        if planned is None:
            planned = self._deterministic_plan(query, entitled)
        tool_name, tool_args = planned
        return {
            **state,
            "plan": tool_name or "answer_from_rag",
            "tool_name": tool_name,
            "tool_args": tool_args,
            "steps": self._append(state, "plan"),
        }

    def _route_after_plan(self, state: AgentState) -> str:
        return "act" if state.get("tool_name") else "respond"

    async def _act(self, state: AgentState) -> AgentState:
        principal = self._principal(state)
        tool_name = state.get("tool_name") or ""
        spec = self.mcp.registry.get(tool_name)
        if spec.high_impact:
            approval = self.hitl.request(
                principal.subject,
                tool_name,
                state.get("tool_args") or {},
                key_id=principal.key_id,
            )
            return {
                **state,
                "status": "awaiting_approval",
                "approval_id": approval.approval_id,
                "steps": self._append(state, "hitl_wait"),
            }
        request_id = str(uuid.uuid4())
        arguments = state.get("tool_args") or {}

        def _invoke(**kwargs: Any) -> dict[str, Any]:
            return self.mcp.call(principal, tool_name, kwargs, request_id)["result"]

        result = await self.sandbox.execute(
            tool_name,
            _invoke,
            arguments,
            entitled=allowed_tools(self.policy, principal),
        )
        return {
            **state,
            "tool_result": result,
            "steps": self._append(state, "act"),
        }

    async def _respond(self, state: AgentState) -> AgentState:
        if state.get("status") == "awaiting_approval":
            return {**state, "steps": self._append(state, "respond_hitl")}
        context = " ".join(item["text"] for item in state.get("retrieved") or [])
        tool_blob = json.dumps(state.get("tool_result") or {})
        prompt = (
            f"{state['query']}\nRAG context: {context}\nTool result: {tool_blob}"
        )
        principal = self._principal(state)
        messages = [ChatMessage(role="user", content=prompt)]
        instructions = (state.get("prompt_instructions") or "").strip()
        if instructions:
            messages = [ChatMessage(role="system", content=instructions), *messages]
        completion = await self.llm.complete(
            principal,
            ChatCompletionRequest(
                model=state.get("model") or "mock-chat",
                messages=messages,
            ),
        )
        answer = completion.choices[0]["message"].get("content") or ""
        return {
            **state,
            "answer": answer,
            "status": "completed",
            "steps": self._append(state, "respond"),
        }

    async def run(
        self,
        query: str,
        principal: Principal,
        model: str = "mock-chat",
        prompt_id: str | None = None,
        prompt_version: str | None = None,
    ) -> dict[str, Any]:
        with span("agent.run", subject=principal.subject, model=model):
            require_model(self.policy, principal, model)
            prompt_instructions = ""
            resolved_version = prompt_version
            if prompt_id:
                from evals.registry import resolve_prompt

                prompt = resolve_prompt(prompt_id, prompt_version, self.prompts_dir)
                prompt_instructions = str(prompt.get("template") or "").strip()
                resolved_version = str(prompt.get("version") or prompt_version or "")
            state: AgentState = {
                "query": query,
                "prompt_instructions": prompt_instructions,
                "principal_key": principal.key_id,
                "model": model,
                "steps": [],
                "status": "running",
            }
            final = await self.graph.ainvoke(state)
            payload = dict(final)
            if prompt_id:
                payload["prompt_id"] = prompt_id
                payload["prompt_version"] = resolved_version
            return payload

    def authorize_reviewer(self, item_subject: str, item_key_id: str, reviewer: Principal) -> None:
        groups = set(reviewer.groups)
        if "platform-admin" not in groups and "reviewer" not in groups:
            raise PermissionError("HITL review requires a reviewer or platform-admin role")
        if reviewer.subject == item_subject or (item_key_id and reviewer.key_id == item_key_id):
            raise PermissionError("self-approval is not allowed")

    async def resume_after_approval(
        self,
        approval_id: str,
        approve: bool,
        reviewer: Principal,
    ) -> dict[str, Any]:
        item = self.hitl.get(approval_id)
        self.authorize_reviewer(item.subject, item.key_id, reviewer)
        item = self.hitl.decide(
            approval_id,
            approve,
            decided_by=reviewer.subject,
            decided_by_key=reviewer.key_id,
        )
        if not approve:
            return {
                "status": "rejected",
                "approval_id": approval_id,
                "decided_by": item.decided_by,
            }
        requester = self.identity_lookup(item.key_id or item.subject)
        request_id = str(uuid.uuid4())

        def _invoke(**kwargs: Any) -> dict[str, Any]:
            return self.mcp.call(
                requester,
                item.tool,
                kwargs,
                request_id,
                approval_id=approval_id,
            )["result"]

        result = await self.sandbox.execute(
            item.tool,
            _invoke,
            item.arguments,
            entitled=allowed_tools(self.policy, requester),
        )
        return {
            "status": "completed",
            "approval_id": approval_id,
            "tool_result": result,
            "decided_by": item.decided_by,
        }
