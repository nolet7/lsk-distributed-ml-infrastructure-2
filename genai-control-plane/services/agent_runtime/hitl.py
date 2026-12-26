"""Human-in-the-loop approval hook for high-impact actions."""

from __future__ import annotations

import uuid
from dataclasses import asdict, dataclass, field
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
    def __init__(self, store: Any | None = None) -> None:
        self._items: dict[str, ApprovalRequest] = {}
        self.store = store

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
        if self.store is not None:
            self.store.upsert_approval(asdict(item))
        return item

    def decide(
        self,
        approval_id: str,
        approve: bool,
        decided_by: str,
        decided_by_key: str | None = None,
    ) -> ApprovalRequest:
        item = self.get(approval_id)
        if item.status != "pending":
            raise ValueError("approval already decided")
        item.status = "approved" if approve else "rejected"
        item.decided_by = decided_by
        item.decided_by_key = decided_by_key
        self._items[approval_id] = item
        if self.store is not None:
            self.store.upsert_approval(asdict(item))
        return item

    def get(self, approval_id: str) -> ApprovalRequest:
        if self.store is not None:
            payload = self.store.get_approval(approval_id)
            if payload is None:
                raise KeyError(approval_id)
            item = ApprovalRequest(**payload)
            self._items[approval_id] = item
            return item
        return self._items[approval_id]

    def list_pending(self) -> list[ApprovalRequest]:
        return [item for item in self.list_all() if item.status == "pending"]

    def list_all(self) -> list[ApprovalRequest]:
        if self.store is not None:
            items = [ApprovalRequest(**payload) for payload in self.store.list_approvals()]
            self._items = {item.approval_id: item for item in items}
            return items
        return list(self._items.values())
