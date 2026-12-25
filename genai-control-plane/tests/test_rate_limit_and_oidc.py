from fastapi.testclient import TestClient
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


def test_oidc_issues_virtual_key(client: TestClient) -> None:
    issued = client.post(
        "/v1/keys/from-oidc",
        json={
            "subject": "erin@examplecorp.com",
            "groups": ["Engineering"],
            "business_unit": "engineering",
            "key": "vk-erin",
        },
    )
    assert issued.status_code == 200
    models = client.get("/v1/models", headers={"Authorization": "Bearer vk-erin"})
    assert models.status_code == 200
    ids = {item["id"] for item in models.json()["data"]}
    assert "mock-large" in ids
