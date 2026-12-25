"""Group entitlements for models, tools, and RAG collections."""

from __future__ import annotations

from services.common.identity import GroupPolicy, PolicyBundle, Principal


class EntitlementError(PermissionError):
    """Raised when a principal lacks an entitlement."""


def _policies(policy: PolicyBundle, principal: Principal) -> list[GroupPolicy]:
    found = [policy.groups[name] for name in principal.groups if name in policy.groups]
    if not found:
        raise EntitlementError("principal has no recognized groups")
    return found


def allowed_models(policy: PolicyBundle, principal: Principal) -> set[str]:
    models: set[str] = set()
    for group in _policies(policy, principal):
        models.update(group.models)
    return models


def allowed_tools(policy: PolicyBundle, principal: Principal) -> set[str]:
    tools: set[str] = set()
    for group in _policies(policy, principal):
        tools.update(group.tools)
    return tools


def allowed_collections(policy: PolicyBundle, principal: Principal) -> set[str]:
    collections: set[str] = set()
    for group in _policies(policy, principal):
        collections.update(group.rag_collections)
    return collections


def require_model(policy: PolicyBundle, principal: Principal, model: str) -> None:
    if model not in allowed_models(policy, principal):
        raise EntitlementError(f"group is not entitled to model '{model}'")


def require_tool(policy: PolicyBundle, principal: Principal, tool: str) -> None:
    if tool not in allowed_tools(policy, principal):
        raise EntitlementError(f"group is not entitled to tool '{tool}'")


def effective_rpm(policy: PolicyBundle, principal: Principal) -> int:
    return max(group.rpm for group in _policies(policy, principal))


def effective_token_budget(policy: PolicyBundle, principal: Principal) -> int:
    return max(group.monthly_token_budget for group in _policies(policy, principal))


def effective_spend_cap(policy: PolicyBundle, principal: Principal) -> float:
    return max(group.monthly_spend_cap_usd for group in _policies(policy, principal))
