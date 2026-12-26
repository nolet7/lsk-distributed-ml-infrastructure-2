"""Token accounting, spend caps, and per-business-unit cost ledger."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, datetime
from threading import Lock
from typing import Any


class BudgetExceeded(PermissionError):
    """Raised when token budget or spend cap is exhausted."""


@dataclass
class LedgerEntry:
    timestamp: str
    business_unit: str
    subject: str
    model: str
    prompt_tokens: int
    completion_tokens: int
    cost_usd: float
    request_id: str
    key_id: str = ""


@dataclass
class UsageTotals:
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cost_usd: float = 0.0
    requests: int = 0


@dataclass
class CostLedger:
    pricing: dict[str, dict[str, float]]
    store: Any | None = None
    entries: list[LedgerEntry] = field(default_factory=list)
    by_bu: dict[str, UsageTotals] = field(default_factory=lambda: defaultdict(UsageTotals))
    by_key: dict[str, UsageTotals] = field(default_factory=lambda: defaultdict(UsageTotals))
    _lock: Lock = field(default_factory=Lock)

    def estimate(self, model: str, prompt_tokens: int, completion_tokens: int) -> float:
        prices = self.pricing.get(model, {"prompt": 0.0002, "completion": 0.0004})
        return (prompt_tokens / 1000.0) * prices["prompt"] + (
            completion_tokens / 1000.0
        ) * prices["completion"]

    def _key_totals(self, key_id: str) -> UsageTotals:
        if self.store is not None:
            totals = self.store.ledger_totals_for_key(key_id)
            return UsageTotals(
                prompt_tokens=int(totals["prompt_tokens"]),
                completion_tokens=int(totals["completion_tokens"]),
                cost_usd=float(totals["cost_usd"]),
                requests=int(totals["requests"]),
            )
        return self.by_key[key_id]

    def assert_within_budget(
        self,
        key_id: str,
        token_budget: int,
        spend_cap: float,
        extra_tokens: int,
        extra_cost: float,
    ) -> None:
        totals = self._key_totals(key_id)
        used_tokens = totals.prompt_tokens + totals.completion_tokens
        if used_tokens + extra_tokens > token_budget:
            raise BudgetExceeded("monthly token budget exceeded")
        if totals.cost_usd + extra_cost > spend_cap:
            raise BudgetExceeded("monthly spend cap exceeded")

    def record(
        self,
        *,
        key_id: str,
        business_unit: str,
        subject: str,
        model: str,
        prompt_tokens: int,
        completion_tokens: int,
        request_id: str,
    ) -> LedgerEntry:
        cost = self.estimate(model, prompt_tokens, completion_tokens)
        entry = LedgerEntry(
            timestamp=datetime.now(UTC).isoformat(),
            business_unit=business_unit,
            subject=subject,
            model=model,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            cost_usd=cost,
            request_id=request_id,
            key_id=key_id,
        )
        with self._lock:
            self.entries.append(entry)
            for bucket in (self.by_bu[business_unit], self.by_key[key_id]):
                bucket.prompt_tokens += prompt_tokens
                bucket.completion_tokens += completion_tokens
                bucket.cost_usd += cost
                bucket.requests += 1
            if self.store is not None:
                self.store.insert_ledger_entry(
                    {
                        "timestamp": entry.timestamp,
                        "business_unit": entry.business_unit,
                        "subject": entry.subject,
                        "model": entry.model,
                        "prompt_tokens": entry.prompt_tokens,
                        "completion_tokens": entry.completion_tokens,
                        "cost_usd": entry.cost_usd,
                        "request_id": entry.request_id,
                        "key_id": entry.key_id,
                    }
                )
        return entry

    def snapshot(self) -> dict[str, dict[str, float | int]]:
        if self.store is not None:
            return self.store.ledger_snapshot()
        return {
            bu: {
                "prompt_tokens": totals.prompt_tokens,
                "completion_tokens": totals.completion_tokens,
                "cost_usd": round(totals.cost_usd, 8),
                "requests": totals.requests,
            }
            for bu, totals in self.by_bu.items()
        }
