"""Synchronous and asynchronous client for the GenAI control plane."""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterator
from typing import Any

import httpx
from services.common.identity import sign_oidc_assertion


class PlatformAPIError(RuntimeError):
    def __init__(self, status_code: int, detail: Any) -> None:
        super().__init__(f"HTTP {status_code}: {detail}")
        self.status_code = status_code
        self.detail = detail


class GenAIPlatformClient:
    """Installable typed client covering onboarding, chat, MCP, agents, and usage."""

    def __init__(
        self,
        base_url: str = "http://127.0.0.1:8080",
        api_key: str | None = None,
        *,
        timeout_s: float = 30.0,
        transport: httpx.BaseTransport | None = None,
        async_transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        headers = self._headers()
        self._client = httpx.Client(
            base_url=self.base_url,
            timeout=timeout_s,
            headers=headers,
            transport=transport,
        )
        self._async = httpx.AsyncClient(
            base_url=self.base_url,
            timeout=timeout_s,
            headers=headers,
            transport=async_transport,
        )

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        return headers

    def close(self) -> None:
        self._client.close()

    async def aclose(self) -> None:
        await self._async.aclose()
        self.close()

    def __enter__(self) -> GenAIPlatformClient:
        return self

    def __exit__(self, *args: object) -> None:
        self.close()

    async def __aenter__(self) -> GenAIPlatformClient:
        return self

    async def __aexit__(self, *args: object) -> None:
        await self.aclose()

    def _raise(self, response: httpx.Response) -> None:
        if response.status_code >= 400:
            try:
                detail = response.json()
            except Exception:
                detail = response.text
            raise PlatformAPIError(response.status_code, detail)

    def _json(self, response: httpx.Response) -> dict[str, Any]:
        self._raise(response)
        data = response.json()
        if not isinstance(data, dict):
            return {"data": data}
        return data

    def health(self) -> dict[str, Any]:
        return self._json(self._client.get("/health"))

    async def ahealth(self) -> dict[str, Any]:
        return self._json(await self._async.get("/health"))

    def issue_key(
        self,
        *,
        subject: str,
        groups: list[str],
        business_unit: str,
        key: str,
        hmac_secret: str,
        assertion: str | None = None,
    ) -> dict[str, Any]:
        token = assertion or sign_oidc_assertion(hmac_secret, subject, groups, business_unit)
        return self._json(
            self._client.post(
                "/v1/keys/from-oidc",
                json={
                    "subject": subject,
                    "groups": groups,
                    "business_unit": business_unit,
                    "key": key,
                    "assertion": token,
                },
            )
        )

    async def aissue_key(
        self,
        *,
        subject: str,
        groups: list[str],
        business_unit: str,
        key: str,
        hmac_secret: str,
        assertion: str | None = None,
    ) -> dict[str, Any]:
        token = assertion or sign_oidc_assertion(hmac_secret, subject, groups, business_unit)
        return self._json(
            await self._async.post(
                "/v1/keys/from-oidc",
                json={
                    "subject": subject,
                    "groups": groups,
                    "business_unit": business_unit,
                    "key": key,
                    "assertion": token,
                },
            )
        )

    def chat(
        self,
        messages: list[dict[str, Any]],
        *,
        model: str = "mock-chat",
        prompt_id: str | None = None,
        prompt_version: str | None = None,
        stream: bool = False,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {"model": model, "messages": messages, "stream": stream}
        if prompt_id:
            payload["prompt_id"] = prompt_id
        if prompt_version:
            payload["prompt_version"] = prompt_version
        return self._json(self._client.post("/v1/chat/completions", json=payload))

    async def achat(
        self,
        messages: list[dict[str, Any]],
        *,
        model: str = "mock-chat",
        prompt_id: str | None = None,
        prompt_version: str | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {"model": model, "messages": messages, "stream": False}
        if prompt_id:
            payload["prompt_id"] = prompt_id
        if prompt_version:
            payload["prompt_version"] = prompt_version
        return self._json(await self._async.post("/v1/chat/completions", json=payload))

    def chat_stream(
        self,
        messages: list[dict[str, Any]],
        *,
        model: str = "mock-chat",
        prompt_id: str | None = None,
    ) -> Iterator[str]:
        payload: dict[str, Any] = {"model": model, "messages": messages, "stream": True}
        if prompt_id:
            payload["prompt_id"] = prompt_id
        with self._client.stream("POST", "/v1/chat/completions", json=payload) as response:
            self._raise(response)
            for line in response.iter_lines():
                if line:
                    yield line

    async def achat_stream(
        self,
        messages: list[dict[str, Any]],
        *,
        model: str = "mock-chat",
        prompt_id: str | None = None,
    ) -> AsyncIterator[str]:
        payload: dict[str, Any] = {"model": model, "messages": messages, "stream": True}
        if prompt_id:
            payload["prompt_id"] = prompt_id
        async with self._async.stream("POST", "/v1/chat/completions", json=payload) as response:
            self._raise(response)
            async for line in response.aiter_lines():
                if line:
                    yield line

    def list_tools(self) -> dict[str, Any]:
        return self._json(self._client.get("/mcp/tools"))

    async def alist_tools(self) -> dict[str, Any]:
        return self._json(await self._async.get("/mcp/tools"))

    def call_tool(
        self,
        name: str,
        arguments: dict[str, Any] | None = None,
        approval_id: str | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {"name": name, "arguments": arguments or {}}
        if approval_id:
            payload["approval_id"] = approval_id
        return self._json(self._client.post("/mcp/tools/call", json=payload))

    async def acall_tool(
        self,
        name: str,
        arguments: dict[str, Any] | None = None,
        approval_id: str | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {"name": name, "arguments": arguments or {}}
        if approval_id:
            payload["approval_id"] = approval_id
        return self._json(await self._async.post("/mcp/tools/call", json=payload))

    def mcp_rpc(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        request_id: Any = 1,
    ) -> dict[str, Any]:
        return self._json(
            self._client.post(
                "/mcp/rpc",
                json={"jsonrpc": "2.0", "id": request_id, "method": method, "params": params or {}},
            )
        )

    async def amcp_rpc(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        request_id: Any = 1,
    ) -> dict[str, Any]:
        return self._json(
            await self._async.post(
                "/mcp/rpc",
                json={"jsonrpc": "2.0", "id": request_id, "method": method, "params": params or {}},
            )
        )

    def run_agent(
        self,
        query: str,
        *,
        model: str = "mock-chat",
        prompt_id: str | None = None,
        prompt_version: str | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {"query": query, "model": model}
        if prompt_id:
            payload["prompt_id"] = prompt_id
        if prompt_version:
            payload["prompt_version"] = prompt_version
        return self._json(self._client.post("/v1/agents/run", json=payload))

    async def arun_agent(
        self,
        query: str,
        *,
        model: str = "mock-chat",
        prompt_id: str | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {"query": query, "model": model}
        if prompt_id:
            payload["prompt_id"] = prompt_id
        return self._json(await self._async.post("/v1/agents/run", json=payload))

    def list_approvals(self) -> dict[str, Any]:
        return self._json(self._client.get("/v1/agents/approvals"))

    async def alist_approvals(self) -> dict[str, Any]:
        return self._json(await self._async.get("/v1/agents/approvals"))

    def review_approval(self, approval_id: str, approve: bool) -> dict[str, Any]:
        return self._json(
            self._client.post(
                f"/v1/agents/approvals/{approval_id}",
                json={"approve": approve},
            )
        )

    async def areview_approval(self, approval_id: str, approve: bool) -> dict[str, Any]:
        return self._json(
            await self._async.post(
                f"/v1/agents/approvals/{approval_id}",
                json={"approve": approve},
            )
        )

    def usage(self) -> dict[str, Any]:
        return self._json(self._client.get("/v1/usage"))

    async def ausage(self) -> dict[str, Any]:
        return self._json(await self._async.get("/v1/usage"))
