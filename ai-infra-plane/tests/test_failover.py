"""Simulate a primary replica outage and fail over to the secondary replica."""

from __future__ import annotations

import httpx
import pytest
from httpx import ASGITransport
from services.model_serving.app import create_app
from services.model_serving.config import Settings
from services.model_serving.failover import ReplicaRouter
from services.model_serving.metrics import ServingMetrics


@pytest.mark.asyncio
async def test_primary_outage_fails_over_to_secondary() -> None:
    primary_app = create_app(Settings(replica_id="primary", inject_fault=True))
    secondary_app = create_app(Settings(replica_id="secondary", inject_fault=False))
    metrics = ServingMetrics()
    async with httpx.AsyncClient(
        transport=ASGITransport(app=primary_app),
        base_url="http://primary.test",
    ) as primary:
        async with httpx.AsyncClient(
            transport=ASGITransport(app=secondary_app),
            base_url="http://secondary.test",
        ) as secondary:
            ready = await primary.get("/readyz")
            assert ready.status_code == 503
            router = ReplicaRouter(primary=primary, secondary=secondary, metrics=metrics)
            body, served_by = await router.complete(
                {
                    "model": "local-cpu-llama",
                    "messages": [{"role": "user", "content": "failover after primary outage"}],
                }
            )
    assert served_by == "secondary"
    assert body["replica_id"] == "secondary"
    assert body["fallback_from"] == "primary"
    assert "CPU-LOCAL[local-cpu-llama]" in body["choices"][0]["message"]["content"]
    rendered = metrics.render().decode()
    assert "serving_failovers_total" in rendered


@pytest.mark.asyncio
async def test_healthy_primary_does_not_fail_over() -> None:
    primary_app = create_app(Settings(replica_id="primary"))
    secondary_app = create_app(Settings(replica_id="secondary"))
    async with httpx.AsyncClient(
        transport=ASGITransport(app=primary_app),
        base_url="http://primary.test",
    ) as primary:
        async with httpx.AsyncClient(
            transport=ASGITransport(app=secondary_app),
            base_url="http://secondary.test",
        ) as secondary:
            router = ReplicaRouter(primary=primary, secondary=secondary)
            body, served_by = await router.complete(
                {"messages": [{"role": "user", "content": "stay on primary"}]}
            )
    assert served_by == "primary"
    assert body["replica_id"] == "primary"
