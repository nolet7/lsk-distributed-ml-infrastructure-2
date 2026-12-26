"""Vector store adapter interface with a local in-memory implementation.

pgvector and Qdrant adapters share this contract so Architecture 2 or an
operator-managed store can be swapped in without changing retrieval policy.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any

import numpy as np


@dataclass
class Chunk:
    chunk_id: str
    document_id: str
    collection: str
    text: str
    acl_groups: set[str]
    embedding: np.ndarray
    metadata: dict[str, Any] = field(default_factory=dict)


class VectorStore(ABC):
    @abstractmethod
    def upsert(self, chunks: list[Chunk]) -> None:
        raise NotImplementedError

    @abstractmethod
    def search(self, embedding: np.ndarray, k: int) -> list[tuple[Chunk, float]]:
        raise NotImplementedError

    @abstractmethod
    def all_chunks(self) -> list[Chunk]:
        raise NotImplementedError


class InMemoryVectorStore(VectorStore):
    def __init__(self) -> None:
        self._chunks: dict[str, Chunk] = {}

    def upsert(self, chunks: list[Chunk]) -> None:
        for chunk in chunks:
            self._chunks[chunk.chunk_id] = chunk

    def search(self, embedding: np.ndarray, k: int) -> list[tuple[Chunk, float]]:
        scored: list[tuple[Chunk, float]] = []
        for chunk in self._chunks.values():
            denom = float(np.linalg.norm(embedding) * np.linalg.norm(chunk.embedding))
            score = 0.0 if denom == 0 else float(np.dot(embedding, chunk.embedding) / denom)
            scored.append((chunk, score))
        scored.sort(key=lambda item: item[1], reverse=True)
        return scored[:k]

    def all_chunks(self) -> list[Chunk]:
        return list(self._chunks.values())


class PgVectorStore(VectorStore):
    """Adapter stub: connect only when an operator supplies an existing DSN."""

    def __init__(self, dsn: str) -> None:
        self.dsn = dsn

    def upsert(self, chunks: list[Chunk]) -> None:
        raise RuntimeError("pgvector adapter requires an existing operator-managed database")

    def search(self, embedding: np.ndarray, k: int) -> list[tuple[Chunk, float]]:
        raise RuntimeError("pgvector adapter requires an existing operator-managed database")

    def all_chunks(self) -> list[Chunk]:
        raise RuntimeError("pgvector adapter requires an existing operator-managed database")


class QdrantStore(VectorStore):
    """Adapter stub: connect only when an operator supplies an existing URL."""

    def __init__(self, url: str) -> None:
        self.url = url

    def upsert(self, chunks: list[Chunk]) -> None:
        raise RuntimeError("Qdrant adapter requires an existing operator-managed cluster")

    def search(self, embedding: np.ndarray, k: int) -> list[tuple[Chunk, float]]:
        raise RuntimeError("Qdrant adapter requires an existing operator-managed cluster")

    def all_chunks(self) -> list[Chunk]:
        raise RuntimeError("Qdrant adapter requires an existing operator-managed cluster")
