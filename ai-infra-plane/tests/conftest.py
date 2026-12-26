"""Shared fixtures for Architecture 2 tests."""

from __future__ import annotations

from collections.abc import AsyncIterator

import httpx
import pytest
from httpx import ASGITransport
from services.model_serving.app import create_app
from services.model_serving.config import Settings


@pytest.fixture
def settings() -> Settings:
    return Settings(
        replica_id="primary",
        engine="cpu",
        require_auth=False,
        max_concurrent=4,
        max_queue=8,
        queue_timeout_s=1.0,
    )


@pytest.fixture
async def client(settings: Settings) -> AsyncIterator[httpx.AsyncClient]:
    app = create_app(settings)
    transport = ASGITransport(app=app)
    async with httpx.AsyncClient(
        transport=transport, base_url="http://serving.test"
    ) as async_client:
        yield async_client
