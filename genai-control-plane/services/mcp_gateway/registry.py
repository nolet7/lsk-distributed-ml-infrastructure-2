"""Central MCP tool registry with JSON-schema contracts."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from jsonschema import Draft202012Validator

from services.mcp_gateway import connectors


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    input_schema: dict[str, Any]
    handler: Callable[..., dict[str, Any]]
    high_impact: bool = False
    read_only: bool = True


class ToolRegistry:
    def __init__(self) -> None:
        self._tools: dict[str, ToolSpec] = {}

    def register(self, spec: ToolSpec) -> None:
        self._tools[spec.name] = spec

    def get(self, name: str) -> ToolSpec:
        if name not in self._tools:
            raise KeyError(f"unknown tool '{name}'")
        return self._tools[name]

    def list_tools(self, allowed: set[str] | None = None) -> list[dict[str, Any]]:
        items = []
        for spec in self._tools.values():
            if allowed is not None and spec.name not in allowed:
                continue
            items.append(
                {
                    "name": spec.name,
                    "description": spec.description,
                    "inputSchema": spec.input_schema,
                    "high_impact": spec.high_impact,
                    "read_only": spec.read_only,
                }
            )
        return items

    def validate_args(self, name: str, arguments: dict[str, Any]) -> None:
        spec = self.get(name)
        validator = Draft202012Validator(spec.input_schema)
        errors = list(validator.iter_errors(arguments))
        if errors:
            raise ValueError(errors[0].message)

    def invoke(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        spec = self.get(name)
        self.validate_args(name, arguments)
        return spec.handler(**arguments)


def default_registry() -> ToolRegistry:
    registry = ToolRegistry()
    registry.register(
        ToolSpec(
            name="erp.lookup_invoice",
            description="Read-only ERP invoice lookup",
            input_schema={
                "type": "object",
                "properties": {"invoice_id": {"type": "string"}},
                "required": ["invoice_id"],
                "additionalProperties": False,
            },
            handler=connectors.lookup_invoice,
        )
    )
    registry.register(
        ToolSpec(
            name="servicenow.get_incident",
            description="Read-only ServiceNow incident lookup",
            input_schema={
                "type": "object",
                "properties": {"incident_id": {"type": "string"}},
                "required": ["incident_id"],
                "additionalProperties": False,
            },
            handler=connectors.get_incident,
        )
    )
    registry.register(
        ToolSpec(
            name="databricks.query_table",
            description="Read-only Databricks table preview",
            input_schema={
                "type": "object",
                "properties": {
                    "table": {"type": "string"},
                    "limit": {"type": "integer", "minimum": 1, "maximum": 50},
                },
                "required": ["table"],
                "additionalProperties": False,
            },
            handler=connectors.query_table,
        )
    )
    registry.register(
        ToolSpec(
            name="calendar.create_event",
            description="High-impact calendar write that requires HITL approval",
            input_schema={
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "when": {"type": "string"},
                },
                "required": ["title", "when"],
                "additionalProperties": False,
            },
            handler=connectors.create_event,
            high_impact=True,
            read_only=False,
        )
    )
    return registry
