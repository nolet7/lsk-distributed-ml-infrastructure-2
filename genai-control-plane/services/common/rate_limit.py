"""Sliding-window rate limiter keyed by virtual key.

Uses Redis when a client or URL is configured so replica counts can share
windows. Unit tests keep the in-memory fallback.
"""

from __future__ import annotations

import time
from collections import defaultdict, deque
from typing import Any


class RateLimitExceeded(PermissionError):
    """Raised when a principal exceeds its sliding-window request budget."""


class SlidingWindowRateLimiter:
    def __init__(
        self,
        window_s: float = 60.0,
        *,
        redis_url: str | None = None,
        redis_client: Any | None = None,
        strict: bool = False,
    ) -> None:
        self.window_s = window_s
        self.strict = strict
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._redis = redis_client
        self._redis_url = redis_url
        self._redis_error: str | None = None
        if self._redis is None and redis_url:
            try:
                import redis

                client = redis.Redis.from_url(redis_url, decode_responses=True)
                client.ping()
                self._redis = client
            except Exception as exc:
                self._redis_error = str(exc)
                self._redis = None

    def ping(self) -> None:
        if self._redis is None:
            if self._redis_url:
                raise RuntimeError(self._redis_error or "redis is not connected")
            return
        self._redis.ping()

    def check(self, key: str, limit: int, now: float | None = None) -> None:
        if self._redis is not None:
            self._check_redis(key, limit, now)
            return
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

    def _check_redis(self, key: str, limit: int, now: float | None) -> None:
        ts = time.time() if now is None else now
        redis_key = f"gcp:rl:{key}"
        cutoff = ts - self.window_s
        pipe = self._redis.pipeline()
        pipe.zremrangebyscore(redis_key, 0, cutoff)
        pipe.zcard(redis_key)
        results = pipe.execute()
        count = int(results[1])
        if count >= limit:
            raise RateLimitExceeded(
                f"rate limit exceeded: {limit} requests / {int(self.window_s)}s"
            )
        member = f"{ts}:{time.time_ns()}"
        pipe = self._redis.pipeline()
        pipe.zadd(redis_key, {member: ts})
        pipe.expire(redis_key, int(self.window_s) + 1)
        pipe.execute()

    def reset(self) -> None:
        self._hits.clear()
        if self._redis is not None:
            keys = list(self._redis.keys("gcp:rl:*"))
            if keys:
                self._redis.delete(*keys)
