"""Virtual API keys and OIDC/SSO-style group claim mapping."""

from __future__ import annotations

import hashlib
import hmac
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml


@dataclass(frozen=True)
class Principal:
    key_id: str
    subject: str
    groups: tuple[str, ...]
    business_unit: str
    source: str = "virtual_key"


@dataclass
class GroupPolicy:
    name: str
    models: set[str]
    tools: set[str]
    rpm: int
    monthly_token_budget: int
    monthly_spend_cap_usd: float
    rag_collections: set[str]


@dataclass
class PolicyBundle:
    groups: dict[str, GroupPolicy]
    virtual_keys: dict[str, Principal]
    oidc_group_map: dict[str, str]
    model_pricing: dict[str, dict[str, float]]
    model_routes: dict[str, str]
    raw: dict[str, Any] = field(default_factory=dict)


def load_policy(path: Path) -> PolicyBundle:
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    groups = {
        name: GroupPolicy(
            name=name,
            models=set(spec["models"]),
            tools=set(spec["tools"]),
            rpm=int(spec["rpm"]),
            monthly_token_budget=int(spec["monthly_token_budget"]),
            monthly_spend_cap_usd=float(spec["monthly_spend_cap_usd"]),
            rag_collections=set(spec["rag_collections"]),
        )
        for name, spec in raw["groups"].items()
    }
    keys = {
        item["key"]: Principal(
            key_id=item["key"],
            subject=item["subject"],
            groups=tuple(item["groups"]),
            business_unit=item["business_unit"],
        )
        for item in raw["virtual_keys"]
    }
    return PolicyBundle(
        groups=groups,
        virtual_keys=keys,
        oidc_group_map=dict(raw.get("oidc_group_map", {})),
        model_pricing=dict(raw.get("model_pricing_usd_per_1k", {})),
        model_routes=dict(raw.get("model_routes", {})),
        raw=raw,
    )


def oidc_assertion_payload(subject: str, groups: list[str], business_unit: str) -> str:
    return f"{subject}|{','.join(sorted(groups))}|{business_unit}"


def sign_oidc_assertion(
    secret: str,
    subject: str,
    groups: list[str],
    business_unit: str,
) -> str:
    payload = oidc_assertion_payload(subject, groups, business_unit)
    return hmac.new(secret.encode("utf-8"), payload.encode("utf-8"), hashlib.sha256).hexdigest()


def verify_oidc_assertion(
    secret: str,
    assertion: str,
    subject: str,
    groups: list[str],
    business_unit: str,
) -> None:
    expected = sign_oidc_assertion(secret, subject, groups, business_unit)
    if not hmac.compare_digest(expected, assertion):
        raise PermissionError("OIDC assertion failed verification")


def verify_oidc_jwt(
    token: str,
    *,
    jwks_url: str,
    issuer: str,
    audience: str,
    jwks_client: Any | None = None,
) -> dict[str, Any]:
    """Verify an OIDC JWT against a JWKS endpoint."""
    try:
        import jwt
        from jwt import PyJWKClient
    except ImportError as exc:  # pragma: no cover
        raise PermissionError("PyJWT is required for JWKS verification") from exc
    try:
        client = jwks_client or PyJWKClient(jwks_url)
        signing_key = client.get_signing_key_from_jwt(token)
        claims = jwt.decode(
            token,
            signing_key.key,
            algorithms=["RS256", "RS384", "RS512", "ES256"],
            audience=audience,
            issuer=issuer,
        )
    except Exception as exc:
        raise PermissionError(f"OIDC JWT verification failed: {exc}") from exc
    if not isinstance(claims, dict):
        raise PermissionError("OIDC JWT claims were not an object")
    return claims


def claims_to_oidc_fields(claims: dict[str, Any]) -> tuple[str, list[str], str]:
    subject = str(claims.get("sub") or claims.get("email") or "")
    if not subject:
        raise PermissionError("OIDC JWT is missing a subject claim")
    raw_groups = claims.get("groups") or claims.get("roles") or []
    if isinstance(raw_groups, str):
        groups = [raw_groups]
    else:
        groups = [str(item) for item in raw_groups]
    business_unit = str(claims.get("business_unit") or claims.get("bu") or "")
    if not business_unit:
        raise PermissionError("OIDC JWT is missing a business_unit claim")
    return subject, groups, business_unit


class IdentityStore:
    def __init__(self, policy: PolicyBundle, store: Any | None = None) -> None:
        self.policy = policy
        self.store = store

    def authenticate_key(self, api_key: str | None) -> Principal:
        if not api_key:
            raise PermissionError("missing virtual API key")
        token = api_key.removeprefix("Bearer ").strip()
        principal = self.policy.virtual_keys.get(token)
        if principal is None and self.store is not None:
            issued = self.store.get_issued_key(token)
            if issued is not None:
                principal = Principal(
                    key_id=issued["key_id"],
                    subject=issued["subject"],
                    groups=issued["groups"],
                    business_unit=issued["business_unit"],
                    source=issued["source"],
                )
                self.policy.virtual_keys[token] = principal
        if principal is None:
            raise PermissionError("unknown virtual API key")
        return principal

    def principal_from_oidc(
        self,
        subject: str,
        group_claims: list[str],
        business_unit: str,
    ) -> Principal:
        mapped = []
        for claim in group_claims:
            group = self.policy.oidc_group_map.get(claim)
            if group:
                mapped.append(group)
        if not mapped:
            raise PermissionError("OIDC group claims did not map to a platform group")
        return Principal(
            key_id=f"oidc:{subject}",
            subject=subject,
            groups=tuple(mapped),
            business_unit=business_unit,
            source="oidc",
        )

    def issue_virtual_key(self, principal: Principal, key: str) -> Principal:
        issued = Principal(
            key_id=key,
            subject=principal.subject,
            groups=principal.groups,
            business_unit=principal.business_unit,
            source="virtual_key",
        )
        self.policy.virtual_keys[key] = issued
        if self.store is not None:
            self.store.upsert_issued_key(
                key_id=issued.key_id,
                subject=issued.subject,
                groups=issued.groups,
                business_unit=issued.business_unit,
                source=issued.source,
            )
        return issued
