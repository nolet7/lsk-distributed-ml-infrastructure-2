"""Combined guardrail pipeline used by the LLM gateway and agent runtime."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from services.common.metrics import GUARDRAIL_BLOCKS, GUARDRAIL_REDACTIONS
from services.common.telemetry import span
from services.guardrails.injection import detect_injection
from services.guardrails.pii import redact_pii
from services.guardrails.schema import SchemaValidationError, validate_json_schema


class GuardrailBlocked(PermissionError):
    """Raised when a request or response is blocked by policy."""


@dataclass
class GuardrailDecision:
    allowed: bool
    text: str
    reasons: list[str] = field(default_factory=list)
    redactions: list[str] = field(default_factory=list)


def inspect_input(text: str) -> GuardrailDecision:
    with span("guardrails.input"):
        injection = detect_injection(text)
        if injection.blocked:
            for reason in injection.reasons:
                GUARDRAIL_BLOCKS.labels(reason=reason).inc()
            raise GuardrailBlocked(f"prompt injection detected: {', '.join(injection.reasons)}")
        redacted, findings = redact_pii(text)
        for finding in findings:
            GUARDRAIL_REDACTIONS.labels(entity=finding.entity).inc()
        return GuardrailDecision(
            allowed=True,
            text=redacted,
            redactions=[finding.entity for finding in findings],
        )


def inspect_output(text: str, schema: dict[str, Any] | None = None) -> GuardrailDecision:
    with span("guardrails.output"):
        redacted, findings = redact_pii(text)
        for finding in findings:
            GUARDRAIL_REDACTIONS.labels(entity=finding.entity).inc()
        if schema is not None:
            try:
                validate_json_schema(redacted, schema)
            except SchemaValidationError as exc:
                GUARDRAIL_BLOCKS.labels(reason="schema_validation").inc()
                raise GuardrailBlocked(str(exc)) from exc
        return GuardrailDecision(
            allowed=True,
            text=redacted,
            redactions=[finding.entity for finding in findings],
        )
