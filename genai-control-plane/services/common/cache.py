"""Exact and semantic response cache with in-memory and Redis backends."""

from __future__ import annotations

import hashlib
import json
import time
from dataclasses import dataclass
from typing import Any, Protocol

import numpy as np

from services.common.embeddings import cosine, hashing_embed

SEMANTIC_INDEX_KEY = "gcp:cache:semantic:index"


class CacheBackend(Protocol):
    def get(self, key: str) -> str | None: ...

    def set(self, key: str, value: str, ttl_s: int) -> None: ...

    def keys(self) -> list[str]: ...


class MemoryCacheBackend:
    def __init__(self) -> None:
        self._store: dict[str, tuple[float, str]] = {}

    def get(self, key: str) -> str | None:
        item = self._store.get(key)
        if item is None:
            return None
        expires, value = item
        if expires < time.time():
            self._store.pop(key, None)
            return None
        return value

    def set(self, key: str, value: str, ttl_s: int) -> None:
        self._store[key] = (time.time() + ttl_s, value)

    def keys(self) -> list[str]:
        now = time.time()
        live = []
        for key, (expires, _) in list(self._store.items()):
            if expires < now:
                self._store.pop(key, None)
            else:
                live.append(key)
        return live


class RedisCacheBackend:
    """Redis backend used when GCP_REDIS_URL is set and Redis is reachable."""

    def __init__(self, url: str | None = None, client: Any | None = None) -> None:
        if client is not None:
            self._client = client
        else:
            import redis

            if not url:
                raise ValueError("Redis URL is required")
            self._client = redis.Redis.from_url(url, decode_responses=True)
            self._client.ping()

    def get(self, key: str) -> str | None:
        value = self._client.get(key)
        return value if isinstance(value, str) else None

    def set(self, key: str, value: str, ttl_s: int) -> None:
        self._client.setex(key, ttl_s, value)

    def keys(self) -> list[str]:
        return [str(key) for key in self._client.keys("gcp:cache:*")]


@dataclass
class CacheLookup:
    hit: bool
    kind: str | None
    payload: dict[str, Any] | None


class ResponseCache:
    def __init__(
        self,
        backend: CacheBackend,
        ttl_s: int = 300,
        semantic_threshold: float = 0.92,
    ) -> None:
        self.backend = backend
        self.ttl_s = ttl_s
        self.semantic_threshold = semantic_threshold
        self._semantic_index: list[tuple[str, Any, str]] = []
        self._hydrate_semantic_index()

    def _hydrate_semantic_index(self) -> None:
        raw = self.backend.get(SEMANTIC_INDEX_KEY)
        if not raw:
            return
        loaded: list[tuple[str, Any, str]] = []
        for item in json.loads(raw):
            loaded.append(
                (
                    str(item["scope"]),
                    np.asarray(item["vector"], dtype=np.float32),
                    str(item["payload_key"]),
                )
            )
        self._semantic_index = loaded

    def _persist_semantic_index(self) -> None:
        encoded = json.dumps(
            [
                {
                    "scope": scope,
                    "vector": [float(value) for value in np.asarray(vec).tolist()],
                    "payload_key": payload_key,
                }
                for scope, vec, payload_key in self._semantic_index
            ]
        )
        self.backend.set(SEMANTIC_INDEX_KEY, encoded, self.ttl_s)

    @staticmethod
    def exact_key(
        model: str,
        messages: list[dict[str, Any]],
        principal: str,
        constraints: dict[str, Any] | None = None,
    ) -> str:
        blob = json.dumps(
            {
                "model": model,
                "messages": messages,
                "principal": principal,
                "constraints": constraints or {},
            },
            sort_keys=True,
        )
        digest = hashlib.sha256(blob.encode("utf-8")).hexdigest()
        return f"gcp:cache:exact:{digest}"

    def lookup(
        self,
        model: str,
        messages: list[dict[str, Any]],
        principal: str,
        constraints: dict[str, Any] | None = None,
    ) -> CacheLookup:
        key = self.exact_key(model, messages, principal, constraints)
        raw = self.backend.get(key)
        if raw:
            return CacheLookup(hit=True, kind="exact", payload=json.loads(raw))

        prompt = _messages_text(messages)
        query_vec = hashing_embed(prompt)
        best: tuple[float, dict[str, Any] | None] = (0.0, None)
        semantic_scope = _semantic_scope(principal, model, constraints)
        if not self._semantic_index:
            self._hydrate_semantic_index()
        for stored_principal, vec, payload_key in self._semantic_index:
            if stored_principal != semantic_scope:
                continue
            score = cosine(query_vec, vec)
            if score > best[0]:
                cached = self.backend.get(payload_key)
                if cached:
                    best = (score, json.loads(cached))
        if best[1] is not None and best[0] >= self.semantic_threshold:
            return CacheLookup(hit=True, kind="semantic", payload=best[1])
        return CacheLookup(hit=False, kind=None, payload=None)

    def store(
        self,
        model: str,
        messages: list[dict[str, Any]],
        principal: str,
        payload: dict[str, Any],
        constraints: dict[str, Any] | None = None,
    ) -> None:
        key = self.exact_key(model, messages, principal, constraints)
        encoded = json.dumps(payload)
        self.backend.set(key, encoded, self.ttl_s)
        self._semantic_index.append(
            (
                _semantic_scope(principal, model, constraints),
                hashing_embed(_messages_text(messages)),
                key,
            )
        )
        self._persist_semantic_index()


def build_cache_backend(redis_url: str | None, client: Any | None = None) -> CacheBackend:
    if client is not None:
        return RedisCacheBackend(client=client)
    if redis_url:
        try:
            return RedisCacheBackend(redis_url)
        except Exception:
            return MemoryCacheBackend()
    return MemoryCacheBackend()


def _semantic_scope(
    principal: str,
    model: str,
    constraints: dict[str, Any] | None,
) -> str:
    blob = json.dumps(constraints or {}, sort_keys=True)
    return f"{principal}:{model}:{blob}"


def _messages_text(messages: list[dict[str, Any]]) -> str:
    parts = []
    for message in messages:
        content = message.get("content", "")
        if isinstance(content, str):
            parts.append(content)
    return "\n".join(parts)
