"""Primary/secondary replica router used for provider-outage failover tests."""

from __future__ import annotations

from typing import Any

import httpx

from services.model_serving.metrics import ServingMetrics


class FailoverError(Exception):
    """Raised when both primary and secondary replicas fail."""


class ReplicaRouter:
    def __init__(
        self,
        *,
        primary: httpx.AsyncClient,
        secondary: httpx.AsyncClient,
        metrics: ServingMetrics | None = None,
        api_key: str | None = "local-vllm",
    ) -> None:
        self.primary = primary
        self.secondary = secondary
        self.metrics = metrics
        self.api_key = api_key

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        return headers

    async def _healthy(self, client: httpx.AsyncClient) -> bool:
        try:
            response = await client.get("/readyz")
        except httpx.HTTPError:
            return False
        return response.status_code == 200

    async def complete(self, payload: dict[str, Any]) -> tuple[dict[str, Any], str]:
        primary_ok = await self._healthy(self.primary)
        if primary_ok:
            try:
                response = await self.primary.post(
                    "/v1/chat/completions",
                    headers=self._headers(),
                    json=payload,
                )
                if response.status_code < 500:
                    data = response.json()
                    data["served_by"] = "primary"
                    return data, "primary"
            except httpx.HTTPError:
                primary_ok = False
        if self.metrics:
            self.metrics.failovers_total.labels(
                from_replica="primary", to_replica="secondary"
            ).inc()
        try:
            response = await self.secondary.post(
                "/v1/chat/completions",
                headers=self._headers(),
                json=payload,
            )
        except httpx.HTTPError as exc:
            raise FailoverError(f"secondary replica unreachable: {exc}") from exc
        if response.status_code >= 500:
            raise FailoverError(f"secondary replica HTTP {response.status_code}")
        data = response.json()
        data["served_by"] = "secondary"
        data["fallback_from"] = "primary"
        return data, "secondary"
