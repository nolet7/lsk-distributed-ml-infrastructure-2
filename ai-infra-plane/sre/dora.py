"""DORA metrics computed from recorded deployment and incident events."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from statistics import median
from typing import Any


def _parse(ts: str) -> datetime:
    return datetime.fromisoformat(ts.replace("Z", "+00:00"))


@dataclass(frozen=True)
class DoraReport:
    deployment_frequency: float
    lead_time_hours: float | None
    change_failure_rate: float
    mttr_hours: float | None
    sample_sizes: dict[str, int]

    def as_dict(self) -> dict[str, Any]:
        return {
            "deployment_frequency_per_day": self.deployment_frequency,
            "lead_time_hours": self.lead_time_hours,
            "change_failure_rate": self.change_failure_rate,
            "mttr_hours": self.mttr_hours,
            "sample_sizes": self.sample_sizes,
        }


def compute_dora(events: Iterable[dict[str, Any]]) -> DoraReport:
    recorded = list(events)
    deployments = [event for event in recorded if event.get("type") == "deployment"]
    incidents = [event for event in recorded if event.get("type") == "incident"]
    if not deployments:
        return DoraReport(0.0, None, 0.0, None, {"deployments": 0, "incidents": len(incidents)})

    times = sorted(_parse(event["timestamp"]) for event in deployments)
    span_days = max((times[-1] - times[0]).total_seconds() / 86400, 1.0)
    frequency = len(deployments) / span_days

    lead_times: list[float] = []
    failed = 0
    for event in deployments:
        if event.get("failed"):
            failed += 1
        committed = event.get("committed_at")
        deployed = event.get("timestamp")
        if committed and deployed:
            delta = _parse(deployed) - _parse(committed)
            lead_times.append(delta.total_seconds() / 3600)

    recoveries: list[float] = []
    for incident in incidents:
        started = incident.get("started_at")
        resolved = incident.get("resolved_at")
        if started and resolved:
            recoveries.append((_parse(resolved) - _parse(started)).total_seconds() / 3600)

    return DoraReport(
        deployment_frequency=frequency,
        lead_time_hours=median(lead_times) if lead_times else None,
        change_failure_rate=failed / len(deployments),
        mttr_hours=median(recoveries) if recoveries else None,
        sample_sizes={"deployments": len(deployments), "incidents": len(incidents)},
    )
