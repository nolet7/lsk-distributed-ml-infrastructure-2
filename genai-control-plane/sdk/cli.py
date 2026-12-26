"""Developer onboarding CLI for the GenAI control plane."""

from __future__ import annotations

import argparse
import json
import os
import sys
from typing import Any

from sdk.client import GenAIPlatformClient, PlatformAPIError


def _print(payload: Any) -> None:
    print(json.dumps(payload, indent=2, default=str))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="genai-platform", description="GenAI control plane CLI")
    parser.add_argument("--base-url", default=os.environ.get("GENAI_BASE_URL", "http://127.0.0.1:8080"))
    parser.add_argument("--key", default=os.environ.get("GENAI_API_KEY", "vk-platform-admin"))
    sub = parser.add_subparsers(dest="command", required=True)

    issue = sub.add_parser("issue-key", help="OIDC token exchange / virtual key onboarding")
    issue.add_argument("--subject", required=True)
    issue.add_argument("--groups", required=True, help="Comma-separated OIDC group claims")
    issue.add_argument("--business-unit", required=True)
    issue.add_argument("--new-key", required=True)
    issue.add_argument(
        "--hmac-secret",
        default=os.environ.get("GCP_OIDC_HMAC_SECRET", "local-dev-oidc-secret"),
    )

    chat = sub.add_parser("chat", help="Chat completions")
    chat.add_argument("--model", default="mock-chat")
    chat.add_argument("--message", required=True)
    chat.add_argument("--stream", action="store_true")
    chat.add_argument("--prompt-id", default=None)
    chat.add_argument("--prompt-version", default=None)

    sub.add_parser("mcp-list", help="List entitled MCP tools over REST")
    mcp_call = sub.add_parser("mcp-call", help="Invoke an MCP tool over REST")
    mcp_call.add_argument("--name", required=True)
    mcp_call.add_argument("--arguments", default="{}")
    mcp_call.add_argument("--approval-id", default=None)

    rpc = sub.add_parser("mcp-rpc", help="Invoke MCP JSON-RPC 2.0")
    rpc.add_argument("--method", required=True)
    rpc.add_argument("--params", default="{}")

    agent = sub.add_parser("agent-run", help="Run the governed agent")
    agent.add_argument("--query", required=True)
    agent.add_argument("--model", default="mock-chat")
    agent.add_argument("--prompt-id", default=None)

    sub.add_parser("approvals", help="List HITL approvals")
    review = sub.add_parser("review", help="Approve or reject a HITL request")
    review.add_argument("--approval-id", required=True)
    review.add_argument("--approve", action="store_true")
    review.add_argument("--reject", action="store_true")

    sub.add_parser("usage", help="Inspect the usage / cost ledger")
    sub.add_parser("health", help="Health check")
    return parser


def run_command(args: argparse.Namespace, client: GenAIPlatformClient) -> int:
    if args.command == "health":
        _print(client.health())
        return 0
    if args.command == "issue-key":
        groups = [item.strip() for item in args.groups.split(",") if item.strip()]
        _print(
            client.issue_key(
                subject=args.subject,
                groups=groups,
                business_unit=args.business_unit,
                key=args.new_key,
                hmac_secret=args.hmac_secret,
            )
        )
        return 0
    if args.command == "chat":
        messages = [{"role": "user", "content": args.message}]
        if args.stream:
            for line in client.chat_stream(messages, model=args.model, prompt_id=args.prompt_id):
                print(line)
            return 0
        _print(
            client.chat(
                messages,
                model=args.model,
                prompt_id=args.prompt_id,
                prompt_version=args.prompt_version,
            )
        )
        return 0
    if args.command == "mcp-list":
        _print(client.list_tools())
        return 0
    if args.command == "mcp-call":
        _print(
            client.call_tool(
                args.name,
                json.loads(args.arguments),
                approval_id=args.approval_id,
            )
        )
        return 0
    if args.command == "mcp-rpc":
        _print(client.mcp_rpc(args.method, json.loads(args.params)))
        return 0
    if args.command == "agent-run":
        _print(client.run_agent(args.query, model=args.model, prompt_id=args.prompt_id))
        return 0
    if args.command == "approvals":
        _print(client.list_approvals())
        return 0
    if args.command == "review":
        if args.approve == args.reject:
            raise SystemExit("specify exactly one of --approve or --reject")
        _print(client.review_approval(args.approval_id, approve=args.approve))
        return 0
    if args.command == "usage":
        _print(client.usage())
        return 0
    raise SystemExit(f"unknown command {args.command}")


def main(argv: list[str] | None = None, client: GenAIPlatformClient | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    owns_client = client is None
    client = client or GenAIPlatformClient(base_url=args.base_url, api_key=args.key)
    try:
        return run_command(args, client)
    except PlatformAPIError as exc:
        print(json.dumps({"error": exc.detail, "status_code": exc.status_code}), file=sys.stderr)
        return 1
    finally:
        if owns_client:
            client.close()


if __name__ == "__main__":
    raise SystemExit(main())
