"""Validate the git-based agent and MCP plugin catalog against schema and policy."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

import yaml
from jsonschema import Draft202012Validator
from services.common.config import ROOT
from services.common.identity import load_policy
from services.mcp_gateway.registry import default_registry

CATALOG_DIR = Path(__file__).resolve().parent


def load_catalog(path: Path | None = None) -> dict[str, Any]:
    catalog_path = path or (CATALOG_DIR / "catalog.yaml")
    payload = yaml.safe_load(catalog_path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("catalog must be a mapping")
    return payload


def validate_catalog(
    catalog: dict[str, Any] | None = None,
    *,
    schema_path: Path | None = None,
    policy_path: Path | None = None,
) -> list[str]:
    catalog = catalog or load_catalog()
    schema = json.loads((schema_path or CATALOG_DIR / "schema.json").read_text(encoding="utf-8"))
    errors = [
        error.message
        for error in Draft202012Validator(schema).iter_errors(catalog)
    ]
    policy = load_policy(policy_path or (ROOT / "services" / "common" / "policy.yaml"))
    registry = default_registry()
    registry_tools = {spec.name: spec for spec in registry._tools.values()}
    plugin_ids = {item["id"] for item in catalog.get("plugins") or []}
    known_groups = set(policy.groups)

    for plugin in catalog.get("plugins") or []:
        plugin_id = plugin.get("id")
        if plugin_id not in registry_tools and plugin_id != "rag.search":
            errors.append(f"plugin '{plugin_id}' is not registered in the MCP registry")
        for group in plugin.get("allowed_groups") or []:
            if group not in known_groups:
                errors.append(f"plugin '{plugin_id}' references unknown group '{group}'")
            elif plugin_id not in policy.groups[group].tools:
                errors.append(
                    f"plugin '{plugin_id}' is not entitled for group '{group}' in policy.yaml"
                )
        spec = registry_tools.get(plugin_id)
        if spec is not None and bool(plugin.get("high_impact")) != spec.high_impact:
            errors.append(f"plugin '{plugin_id}' high_impact flag does not match the registry")

    for agent in catalog.get("agents") or []:
        agent_id = agent.get("id")
        for group in agent.get("allowed_groups") or []:
            if group not in known_groups:
                errors.append(f"agent '{agent_id}' references unknown group '{group}'")
                continue
            entitled_tools = policy.groups[group].tools
            entitled_models = policy.groups[group].models
            for tool in agent.get("tools") or []:
                if tool not in plugin_ids:
                    errors.append(f"agent '{agent_id}' references uncatalogued tool '{tool}'")
                if tool not in entitled_tools:
                    errors.append(
                        f"agent '{agent_id}' tool '{tool}' is not entitled for group '{group}'"
                    )
            for model in agent.get("models") or []:
                if model not in entitled_models:
                    errors.append(
                        f"agent '{agent_id}' model '{model}' is not entitled for group '{group}'"
                    )
        high_impact_tools = [
            tool
            for tool in agent.get("tools") or []
            if (registry_tools.get(tool).high_impact if tool in registry_tools else False)
        ]
        if high_impact_tools and not agent.get("hitl_required"):
            errors.append(f"agent '{agent_id}' uses high-impact tools without hitl_required")
    return errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Validate the agent/plugin catalog")
    parser.add_argument("--catalog", type=Path, default=None)
    args = parser.parse_args(argv)
    catalog = load_catalog(args.catalog)
    errors = validate_catalog(catalog)
    if errors:
        print(json.dumps({"ok": False, "errors": errors}, indent=2))
        return 1
    print(
        json.dumps(
            {"ok": True, "agents": len(catalog["agents"]), "plugins": len(catalog["plugins"])}
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
