from __future__ import annotations

import fakeredis
from fastapi.testclient import TestClient
from services.app import create_app
from services.common.config import Settings
from services.common.identity import sign_oidc_assertion
from services.platform import Platform


def _settings(db_url: str) -> Settings:
    return Settings(
        database_url=db_url,
        redis_url="redis://shared-test/0",
        sandbox_mode="in_process",
        cache_enabled=False,
    )


def test_multi_replica_shared_state_and_restart(tmp_path) -> None:
    db_url = f"sqlite:///{tmp_path / 'shared.sqlite'}"
    redis_client = fakeredis.FakeRedis(decode_responses=True)
    settings = _settings(db_url)
    replica_a = Platform(settings, redis_client=redis_client)
    replica_b = Platform(settings, redis_client=redis_client)
    app_a = create_app(platform=replica_a)
    app_b = create_app(platform=replica_b)
    admin = {"Authorization": "Bearer vk-platform-admin"}
    eng = {"Authorization": "Bearer vk-eng-dev"}

    assertion = sign_oidc_assertion(
        "local-dev-oidc-secret",
        "erin@examplecorp.com",
        ["Engineering"],
        "engineering",
    )
    with TestClient(app_a) as client_a, TestClient(app_b) as client_b:
        issued = client_a.post(
            "/v1/keys/from-oidc",
            json={
                "subject": "erin@examplecorp.com",
                "groups": ["Engineering"],
                "business_unit": "engineering",
                "key": "vk-erin-shared",
                "assertion": assertion,
            },
            headers=admin,
        )
        assert issued.status_code == 200
        models = client_b.get("/v1/models", headers={"Authorization": "Bearer vk-erin-shared"})
        assert models.status_code == 200

        pending = client_a.post(
            "/v1/agents/run",
            json={"query": "Please create event for Friday review"},
            headers=eng,
        )
        assert pending.status_code == 200
        approval_id = pending.json()["approval_id"]
        listed = client_b.get("/v1/agents/approvals", headers=admin)
        assert any(item["approval_id"] == approval_id for item in listed.json()["approvals"])
        decided = client_b.post(
            f"/v1/agents/approvals/{approval_id}",
            json={"approve": True},
            headers=admin,
        )
        assert decided.status_code == 200
        assert decided.json()["status"] == "completed"

        chat = client_a.post(
            "/v1/chat/completions",
            json={"model": "mock-chat", "messages": [{"role": "user", "content": "ledger"}]},
            headers=admin,
        )
        assert chat.status_code == 200
        usage_b = client_b.get("/v1/usage", headers=admin)
        assert usage_b.status_code == 200
        assert usage_b.json()["platform"]["requests"] >= 1

        mcp = client_a.post(
            "/mcp/tools/call",
            json={"name": "erp.lookup_invoice", "arguments": {"invoice_id": "INV-1001"}},
            headers={"Authorization": "Bearer vk-finance-analyst"},
        )
        assert mcp.status_code == 200
        audit_b = client_b.get("/mcp/audit", headers=admin)
        assert audit_b.status_code == 200
        assert audit_b.json()["records"]

        replica_a.limiter.check("shared-limit", 1)
        try:
            replica_b.limiter.check("shared-limit", 1)
            raise AssertionError("replica B should observe replica A's Redis rate-limit hit")
        except Exception as exc:
            assert "rate limit exceeded" in str(exc)

    restarted = Platform(settings, redis_client=redis_client)
    app_restarted = create_app(platform=restarted)
    with TestClient(app_restarted) as client:
        models = client.get("/v1/models", headers={"Authorization": "Bearer vk-erin-shared"})
        assert models.status_code == 200
        usage = client.get("/v1/usage", headers=admin)
        assert usage.json()["platform"]["requests"] >= 1
        audit = client.get("/mcp/audit", headers=admin)
        assert audit.json()["records"]
        approvals = client.get("/v1/agents/approvals", headers=admin)
        assert any(item["approval_id"] == approval_id for item in approvals.json()["approvals"])


def test_readyz_strict_backends_fail_when_redis_missing(tmp_path) -> None:
    settings = Settings(
        database_url=f"sqlite:///{tmp_path / 'ready.sqlite'}",
        redis_url="redis://127.0.0.1:1/0",
        strict_backends=True,
        sandbox_mode="in_process",
    )
    platform = Platform(settings)
    app = create_app(platform=platform)
    with TestClient(app) as client:
        response = client.get("/readyz")
        assert response.status_code == 503
        assert response.json()["status"] == "not_ready"
