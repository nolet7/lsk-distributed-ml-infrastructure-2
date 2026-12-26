"""Append-only structured audit log for MCP tool calls."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from threading import Lock
from typing import Any


@dataclass(frozen=True)
class AuditRecord:
    timestamp: str
    request_id: str
    subject: str
    groups: tuple[str, ...]
    tool: str
    redacted_args: dict[str, Any]
    status: str
    latency_ms: float
    error: str | None = None


class AuditLog:
    def __init__(self, path: Path | None = None, store: Any | None = None) -> None:
        self.path = path
        self.store = store
        self._records: list[AuditRecord] = []
        self._lock = Lock()
        if self.path:
            self.path.parent.mkdir(parents=True, exist_ok=True)

    def append(self, record: AuditRecord) -> AuditRecord:
        with self._lock:
            self._records.append(record)
            if self.store is not None:
                self.store.insert_audit(asdict(record))
            if self.path:
                with self.path.open("a", encoding="utf-8") as handle:
                    handle.write(json.dumps(asdict(record)) + "\n")
        return record

    def list(self) -> list[dict[str, Any]]:
        if self.store is not None:
            return self.store.list_audit()
        return [asdict(record) for record in self._records]


def new_record(**kwargs: Any) -> AuditRecord:
    kwargs.setdefault("timestamp", datetime.now(UTC).isoformat())
    return AuditRecord(**kwargs)
