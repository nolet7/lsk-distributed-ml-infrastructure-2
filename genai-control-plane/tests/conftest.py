from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from services.app import app
from services.platform import get_platform, reset_platform


@pytest.fixture(autouse=True)
def isolated_state(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("GCP_DATABASE_URL", f"sqlite:///{tmp_path / 'state.sqlite'}")
    monkeypatch.setenv("GCP_SANDBOX_MODE", "subprocess")
    reset_platform()
    app.state.platform = get_platform()


@pytest.fixture()
def client() -> TestClient:
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture()
def finance_headers() -> dict[str, str]:
    return {"Authorization": "Bearer vk-finance-analyst"}


@pytest.fixture()
def hr_headers() -> dict[str, str]:
    return {"Authorization": "Bearer vk-hr-partner"}


@pytest.fixture()
def eng_headers() -> dict[str, str]:
    return {"Authorization": "Bearer vk-eng-dev"}


@pytest.fixture()
def admin_headers() -> dict[str, str]:
    return {"Authorization": "Bearer vk-platform-admin"}
