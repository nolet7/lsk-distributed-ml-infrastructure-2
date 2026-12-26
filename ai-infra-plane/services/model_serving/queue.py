"""Concurrency gate with bounded queueing and timeout."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager


class QueueFullError(Exception):
    """Raised when the waiting queue is already at capacity."""


class QueueTimeoutError(Exception):
    """Raised when a request waits longer than the configured timeout."""


class RequestGate:
    def __init__(self, max_concurrent: int, max_queue: int, timeout_s: float) -> None:
        self.max_concurrent = max_concurrent
        self.max_queue = max_queue
        self.timeout_s = timeout_s
        self._semaphore = asyncio.Semaphore(max_concurrent)
        self._waiting = 0
        self._lock = asyncio.Lock()

    @property
    def waiting(self) -> int:
        return self._waiting

    async def acquire_slot(self) -> None:
        async with self._lock:
            if self._waiting >= self.max_queue and self._semaphore.locked():
                raise QueueFullError("serving queue is full")
            self._waiting += 1
        try:
            try:
                await asyncio.wait_for(self._semaphore.acquire(), timeout=self.timeout_s)
            except TimeoutError as exc:
                raise QueueTimeoutError("timed out waiting for a serving slot") from exc
        finally:
            async with self._lock:
                self._waiting = max(0, self._waiting - 1)

    def release_slot(self) -> None:
        self._semaphore.release()

    @asynccontextmanager
    async def acquire(self) -> AsyncIterator[None]:
        await self.acquire_slot()
        try:
            yield
        finally:
            self.release_slot()
