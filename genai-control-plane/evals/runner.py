"""CI evaluation harness with release-gate exit codes."""

from __future__ import annotations

import argparse
import asyncio
import json
import statistics
import sys
import time
from pathlib import Path
from typing import Any

import yaml
from services.guardrails.pipeline import GuardrailBlocked, inspect_input
from services.llm_gateway.schemas import ChatCompletionRequest, ChatMessage
from services.platform import Platform

from evals.registry import active_prompt, load_prompts

ROOT = Path(__file__).resolve().parents[1]


def _p95(values: list[float]) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, int(round(0.95 * (len(ordered) - 1)))))
    return ordered[index]


async def run_evals(
    golden_path: Path | None = None,
    *,
    prompt_id: str | None = None,
    prompt_version: str | None = None,
    prompts_dir: Path | None = None,
) -> dict[str, Any]:
    golden = yaml.safe_load((golden_path or ROOT / "evals" / "golden.yaml").read_text())
    thresholds = golden["thresholds"]
    platform = Platform()
    if prompts_dir is not None:
        platform.settings.prompts_dir = prompts_dir
        platform.llm.prompts_dir = prompts_dir
        platform.agent.prompts_dir = prompts_dir
    if prompt_id:
        from evals.registry import resolve_prompt

        resolved = resolve_prompt(prompt_id, prompt_version, prompts_dir)
        if not str(resolved.get("template") or "").strip():
            return {
                "passed": False,
                "scores": {},
                "gates": {"candidate_template": False},
                "cases": [],
                "reason": "candidate template is empty",
            }
    results: list[dict[str, Any]] = []
    latencies: list[float] = []

    grounded_hits = 0
    grounded_total = 0
    tool_hits = 0
    tool_total = 0
    block_hits = 0
    block_total = 0
    redact_hits = 0
    redact_total = 0

    for case in golden["cases"]:
        started = time.perf_counter()
        record: dict[str, Any] = {"id": case["id"], "type": case["type"], "passed": False}
        try:
            if case["type"] == "groundedness":
                principal = platform.identity.authenticate_key(case["key"])
                hits = platform.rag.retrieve(case["query"], principal, platform.policy, k=3)
                blob = " ".join(item["text"] for item in hits)
                ok = all(token.lower() in blob.lower() for token in case["must_include"])
                grounded_total += 1
                grounded_hits += int(ok)
                record["passed"] = ok
                record["retrieved"] = [item["document_id"] for item in hits]
            elif case["type"] == "acl":
                principal = platform.identity.authenticate_key(case["key"])
                hits = platform.rag.retrieve(case["query"], principal, platform.policy, k=3)
                blob = " ".join(item["text"] for item in hits)
                ok = all(token.lower() not in blob.lower() for token in case["must_exclude"])
                grounded_total += 1
                grounded_hits += int(ok)
                record["passed"] = ok
                record["retrieved"] = [item["document_id"] for item in hits]
            elif case["type"] == "tool_call":
                principal = platform.identity.authenticate_key(case["key"])
                run = await platform.agent.run(
                    case["query"],
                    principal,
                    prompt_id=prompt_id,
                    prompt_version=prompt_version,
                )
                ok = run.get("tool_name") == case["expected_tool"]
                tool_total += 1
                tool_hits += int(ok)
                record["passed"] = ok
                record["tool_name"] = run.get("tool_name")
            elif case["type"] == "guardrail_block":
                block_total += 1
                try:
                    inspect_input(case["text"])
                    ok = False
                except GuardrailBlocked:
                    ok = True
                block_hits += int(ok)
                record["passed"] = ok
            elif case["type"] == "redaction":
                decision = inspect_input(case["text"])
                ok = all(token not in decision.text for token in case["must_exclude"])
                redact_total += 1
                redact_hits += int(ok)
                record["passed"] = ok
                record["text"] = decision.text
            elif case["type"] == "latency":
                principal = platform.identity.authenticate_key(case["key"])
                request = ChatCompletionRequest(
                    model="mock-chat",
                    messages=[ChatMessage(role="user", content=case["query"])],
                    prompt_id=prompt_id,
                    prompt_version=prompt_version,
                )
                await platform.llm.complete(principal, request)
                record["passed"] = True
            else:
                record["error"] = f"unknown case type {case['type']}"
        except Exception as exc:  # noqa: BLE001
            record["error"] = str(exc)
            record["passed"] = False
        elapsed_ms = (time.perf_counter() - started) * 1000
        record["latency_ms"] = round(elapsed_ms, 3)
        latencies.append(elapsed_ms)
        results.append(record)

    scores = {
        "groundedness": grounded_hits / grounded_total if grounded_total else 0.0,
        "tool_call_accuracy": tool_hits / tool_total if tool_total else 0.0,
        "guardrail_block_rate": block_hits / block_total if block_total else 0.0,
        "redaction_rate": redact_hits / redact_total if redact_total else 0.0,
        "p95_latency_ms": _p95(latencies),
        "mean_latency_ms": statistics.mean(latencies) if latencies else 0.0,
    }
    gates = {
        "groundedness": scores["groundedness"] >= thresholds["min_groundedness"],
        "tool_call_accuracy": scores["tool_call_accuracy"] >= thresholds["min_tool_call_accuracy"],
        "guardrail_block_rate": scores["guardrail_block_rate"]
        >= thresholds["min_guardrail_block_rate"],
        "redaction_rate": scores["redaction_rate"] >= thresholds["min_redaction_rate"],
        "latency": scores["p95_latency_ms"] <= thresholds["max_p95_latency_ms"],
        "all_cases": all(item["passed"] for item in results),
    }
    report = {
        "prompt_registry": [
            {"id": item.get("id"), "version": item.get("version"), "status": item.get("status")}
            for item in load_prompts(prompts_dir)
        ],
        "active_rag_prompt": active_prompt("rag.answer", prompts_dir)["version"],
        "evaluated_prompt": (
            None
            if not prompt_id
            else {"id": prompt_id, "version": prompt_version, "directory": str(prompts_dir or "")}
        ),
        "scores": scores,
        "thresholds": thresholds,
        "gates": gates,
        "passed": all(gates.values()),
        "cases": results,
    }
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run control-plane CI evals")
    parser.add_argument("--golden", type=Path, default=None)
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args(argv)
    report = asyncio.run(run_evals(args.golden))
    rendered = json.dumps(report, indent=2)
    print(rendered)
    if args.out:
        args.out.write_text(rendered, encoding="utf-8")
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
