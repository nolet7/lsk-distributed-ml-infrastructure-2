import json
import socket
import threading
import time

import httpx
import pytest
import uvicorn
from sdk.cli import main
from sdk.client import GenAIPlatformClient, PlatformAPIError
from services.app import app
from services.platform import get_platform, reset_platform


def _free_port() -> int:
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


@pytest.fixture()
def live_base_url() -> str:
    reset_platform()
    app.state.platform = get_platform()
    port = _free_port()
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    base_url = f"http://127.0.0.1:{port}"
    for _ in range(50):
        try:
            response = httpx.get(f"{base_url}/health", timeout=0.2)
            if response.status_code == 200:
                break
        except httpx.HTTPError:
            time.sleep(0.05)
    else:
        server.should_exit = True
        thread.join(timeout=2)
        raise RuntimeError("control plane test server failed to start")
    yield base_url
    server.should_exit = True
    thread.join(timeout=2)


@pytest.fixture()
def sdk_client(live_base_url: str) -> GenAIPlatformClient:
    client = GenAIPlatformClient(base_url=live_base_url, api_key="vk-platform-admin")
    yield client
    client.close()


def test_sdk_health_chat_stream_mcp_agent_usage(sdk_client: GenAIPlatformClient) -> None:
    assert sdk_client.health()["status"] == "ok"
    chat = sdk_client.chat([{"role": "user", "content": "hello sdk"}])
    assert chat["choices"][0]["message"]["content"].startswith("mock:mock-chat:")
    streamed = list(sdk_client.chat_stream([{"role": "user", "content": "stream sdk"}]))
    assert any("[DONE]" in line for line in streamed)
    tools = {item["name"] for item in sdk_client.list_tools()["tools"]}
    assert "erp.lookup_invoice" in tools
    called = sdk_client.call_tool("erp.lookup_invoice", {"invoice_id": "INV-1001"})
    assert called["result"]["vendor"] == "Northwind Supplies"
    rpc = sdk_client.mcp_rpc("tools/list")
    assert rpc["result"]["tools"]
    usage = sdk_client.usage()
    assert usage


def test_sdk_issue_key_and_hitl_review(
    sdk_client: GenAIPlatformClient,
    live_base_url: str,
) -> None:
    issued = sdk_client.issue_key(
        subject="erin@examplecorp.com",
        groups=["Engineering"],
        business_unit="engineering",
        key="vk-erin-sdk",
        hmac_secret="local-dev-oidc-secret",
    )
    assert issued["key"] == "vk-erin-sdk"
    eng = GenAIPlatformClient(base_url=live_base_url, api_key="vk-eng-dev")
    try:
        run = eng.run_agent("Please create event for Friday review")
        assert run["status"] == "awaiting_approval"
        pending = sdk_client.list_approvals()["approvals"]
        assert any(item["approval_id"] == run["approval_id"] for item in pending)
        decided = sdk_client.review_approval(run["approval_id"], True)
        assert decided["status"] == "completed"
        assert decided["decided_by"] == "dana@examplecorp.com"
    finally:
        eng.close()


@pytest.mark.asyncio
async def test_sdk_async_chat_and_mcp(sdk_client: GenAIPlatformClient) -> None:
    health = await sdk_client.ahealth()
    assert health["status"] == "ok"
    chat = await sdk_client.achat([{"role": "user", "content": "async hello"}])
    assert chat["provider"] == "mock"
    tools = await sdk_client.alist_tools()
    assert tools["tools"]
    rpc = await sdk_client.amcp_rpc("initialize", {"protocolVersion": "2024-11-05"})
    assert "result" in rpc
    lines = [
        line
        async for line in sdk_client.achat_stream([{"role": "user", "content": "async stream"}])
    ]
    assert any("[DONE]" in line for line in lines)
    await sdk_client.aclose()


def test_cli_commands(
    sdk_client: GenAIPlatformClient,
    live_base_url: str,
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert (
        main(
            ["--base-url", live_base_url, "--key", "vk-platform-admin", "health"],
            client=sdk_client,
        )
        == 0
    )
    health = json.loads(capsys.readouterr().out)
    assert health["status"] == "ok"
    assert main(["chat", "--message", "cli hello"], client=sdk_client) == 0
    chat_out = json.loads(capsys.readouterr().out)
    assert chat_out["choices"]
    assert main(["mcp-list"], client=sdk_client) == 0
    listed = json.loads(capsys.readouterr().out)
    assert listed["tools"]
    assert main(["mcp-rpc", "--method", "tools/list"], client=sdk_client) == 0
    rpc = json.loads(capsys.readouterr().out)
    assert rpc["result"]["tools"]
    assert main(["usage"], client=sdk_client) == 0
    usage = json.loads(capsys.readouterr().out)
    assert isinstance(usage, dict)
    assert (
        main(
            [
                "issue-key",
                "--subject",
                "cli@examplecorp.com",
                "--groups",
                "Engineering",
                "--business-unit",
                "engineering",
                "--new-key",
                "vk-cli",
            ],
            client=sdk_client,
        )
        == 0
    )
    issued = json.loads(capsys.readouterr().out)
    assert issued["key"] == "vk-cli"


def test_sdk_denied_tool_raises(live_base_url: str) -> None:
    hr = GenAIPlatformClient(base_url=live_base_url, api_key="vk-hr-partner")
    try:
        with pytest.raises(PlatformAPIError) as exc:
            hr.call_tool("erp.lookup_invoice", {"invoice_id": "INV-1001"})
        assert exc.value.status_code == 403
    finally:
        hr.close()
