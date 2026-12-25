"""In-memory sliding-window rate limiter keyed by virtual key."""

from __future__ import annotations

import time
from collections import defaultdict, deque


class RateLimitExceeded(PermissionError):
    """Raised when a principal exceeds its sliding-window request budget."""


class SlidingWindowRateLimiter:
    def __init__(self, window_s: float = 60.0) -> None:
        self.window_s = window_s
        self._hits: dict[str, deque[float]] = defaultdict(deque)

    def check(self, key: str, limit: int, now: float | None = None) -> None:
        ts = time.monotonic() if now is None else now
        bucket = self._hits[key]
        cutoff = ts - self.window_s
        while bucket and bucket[0] < cutoff:
            bucket.popleft()
        if len(bucket) >= limit:
            raise RateLimitExceeded(
                f"rate limit exceeded: {limit} requests / {int(self.window_s)}s"
            )
        bucket.append(ts)

    def reset(self) -> None:
        self._hits.clear()
