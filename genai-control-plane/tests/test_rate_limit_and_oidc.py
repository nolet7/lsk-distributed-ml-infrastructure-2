from fastapi.testclient import TestClient
from services.common.identity import sign_oidc_assertion
from services.common.rate_limit import RateLimitExceeded, SlidingWindowRateLimiter


def test_sliding_window_rate_limit() -> None:
    limiter = SlidingWindowRateLimiter(window_s=60)
    limiter.check("k", 2, now=1.0)
    limiter.check("k", 2, now=2.0)
    try:
        limiter.check("k", 2, now=3.0)
        raise AssertionError("expected rate limit")
    except RateLimitExceeded:
        pass
    limiter.check("k", 2, now=70.0)


def test_oidc_issues_virtual_key(client: TestClient, admin_headers: dict[str, str]) -> None:
    assertion = sign_oidc_assertion(
        "local-dev-oidc-secret",
        "erin@examplecorp.com",
        ["Engineering"],
        "engineering",
    )
    issued = client.post(
        "/v1/keys/from-oidc",
        json={
            "subject": "erin@examplecorp.com",
            "groups": ["Engineering"],
            "business_unit": "engineering",
            "key": "vk-erin",
            "assertion": assertion,
        },
        headers=admin_headers,
    )
    assert issued.status_code == 200
    models = client.get("/v1/models", headers={"Authorization": "Bearer vk-erin"})
    assert models.status_code == 200
    ids = {item["id"] for item in models.json()["data"]}
    assert "mock-large" in ids


def test_oidc_rejects_unauthenticated_admin_claim(client: TestClient) -> None:
    response = client.post(
        "/v1/keys/from-oidc",
        json={
            "subject": "attacker@examplecorp.com",
            "groups": ["Platform-Admins"],
            "business_unit": "platform",
            "key": "vk-attacker",
            "assertion": "forged",
        },
    )
    assert response.status_code == 401


def test_reset_requires_admin(client: TestClient, finance_headers: dict[str, str]) -> None:
    denied = client.post("/internal/reset")
    assert denied.status_code == 401
    forbidden = client.post("/internal/reset", headers=finance_headers)
    assert forbidden.status_code == 403
