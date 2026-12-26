"""Human-in-the-loop approval hook for high-impact actions."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any


@dataclass
class ApprovalRequest:
    approval_id: str
    subject: str
    tool: str
    arguments: dict[str, Any]
    key_id: str = ""
    status: str = "pending"
    created_at: str = field(default_factory=lambda: datetime.now(UTC).isoformat())
    decided_by: str | None = None
    decided_by_key: str | None = None


class HitlStore:
    def __init__(self) -> None:
        self._items: dict[str, ApprovalRequest] = {}

    def request(
        self,
        subject: str,
        tool: str,
        arguments: dict[str, Any],
        key_id: str = "",
    ) -> ApprovalRequest:
        item = ApprovalRequest(
            approval_id=str(uuid.uuid4()),
            subject=subject,
            tool=tool,
            arguments=arguments,
            key_id=key_id,
        )
        self._items[item.approval_id] = item
        return item

    def decide(
        self,
        approval_id: str,
        approve: bool,
        decided_by: str,
        decided_by_key: str | None = None,
    ) -> ApprovalRequest:
        item = self._items[approval_id]
        if item.status != "pending":
            raise ValueError("approval already decided")
        item.status = "approved" if approve else "rejected"
        item.decided_by = decided_by
        item.decided_by_key = decided_by_key
        return item

    def get(self, approval_id: str) -> ApprovalRequest:
        return self._items[approval_id]

    def list_pending(self) -> list[ApprovalRequest]:
        return [item for item in self._items.values() if item.status == "pending"]

    def list_all(self) -> list[ApprovalRequest]:
        return list(self._items.values())
