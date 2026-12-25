from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from services.app import app
from services.platform import reset_platform


@pytest.fixture()
def client() -> TestClient:
    reset_platform()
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
