"""Vector store adapter interface with in-memory, Qdrant, and pgvector backends.

When no external URL/DSN is configured, Architecture 1 uses the in-memory store
so CPU-only CI stays self-contained. Qdrant and pgvector adapters speak the
real HTTP/SQL protocols and fall back to memory if the configured backend is
unreachable at process start.
"""

from __future__ import annotations

import json
import uuid
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Protocol

import numpy as np

from services.common.embeddings import EMBED_DIM, cosine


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
    def search(
        self,
        embedding: np.ndarray,
        k: int,
        *,
        acl_groups: set[str] | None = None,
        collections: set[str] | None = None,
    ) -> list[tuple[Chunk, float]]:
        raise NotImplementedError

    @abstractmethod
    def all_chunks(self) -> list[Chunk]:
        raise NotImplementedError

    def delete(self, chunk_ids: list[str]) -> None:
        raise NotImplementedError

    def ping(self) -> None:
        return None


def _visible(
    chunk: Chunk,
    acl_groups: set[str] | None,
    collections: set[str] | None,
) -> bool:
    if collections is not None and chunk.collection not in collections:
        return False
    if acl_groups is not None and not chunk.acl_groups.intersection(acl_groups):
        return False
    return True


def _score(query: np.ndarray, candidate: np.ndarray) -> float:
    return cosine(query, candidate)


class InMemoryVectorStore(VectorStore):
    def __init__(self) -> None:
        self._chunks: dict[str, Chunk] = {}

    def upsert(self, chunks: list[Chunk]) -> None:
        for chunk in chunks:
            self._chunks[chunk.chunk_id] = chunk

    def search(
        self,
        embedding: np.ndarray,
        k: int,
        *,
        acl_groups: set[str] | None = None,
        collections: set[str] | None = None,
    ) -> list[tuple[Chunk, float]]:
        scored: list[tuple[Chunk, float]] = []
        for chunk in self._chunks.values():
            if not _visible(chunk, acl_groups, collections):
                continue
            scored.append((chunk, _score(embedding, chunk.embedding)))
        scored.sort(key=lambda item: item[1], reverse=True)
        return scored[:k]

    def all_chunks(self) -> list[Chunk]:
        return list(self._chunks.values())

    def delete(self, chunk_ids: list[str]) -> None:
        for chunk_id in chunk_ids:
            self._chunks.pop(chunk_id, None)

    def ping(self) -> None:
        return None


def _point_id(chunk_id: str) -> str:
    return str(uuid.uuid5(uuid.NAMESPACE_URL, chunk_id))


def _chunk_from_payload(payload: dict[str, Any], vector: list[float] | None) -> Chunk:
    embedding = np.asarray(vector or payload.get("embedding") or [], dtype=np.float32)
    metadata = payload.get("metadata") or {}
    if isinstance(metadata, str):
        metadata = json.loads(metadata)
    return Chunk(
        chunk_id=str(payload["chunk_id"]),
        document_id=str(payload["document_id"]),
        collection=str(payload["collection"]),
        text=str(payload["text"]),
        acl_groups=set(payload.get("acl_groups") or []),
        embedding=embedding,
        metadata=dict(metadata),
    )


class QdrantStore(VectorStore):
    """Qdrant HTTP adapter. Uses the REST API so CI does not need qdrant-client."""

    def __init__(
        self,
        url: str,
        *,
        collection: str = "rag_chunks",
        dim: int = EMBED_DIM,
        client: Any | None = None,
        timeout_s: float = 5.0,
    ) -> None:
        import httpx

        self.url = url.rstrip("/")
        self.collection = collection
        self.dim = dim
        self._owns_client = client is None
        self._client = client or httpx.Client(base_url=self.url, timeout=timeout_s)
        self.ensure_collection()

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def ping(self) -> None:
        response = self._client.get("/healthz")
        if response.status_code >= 400:
            response = self._client.get("/readyz")
        if response.status_code >= 400:
            raise RuntimeError(f"Qdrant ping failed: {response.status_code}")

    def ensure_collection(self) -> None:
        response = self._client.get(f"/collections/{self.collection}")
        if response.status_code == 200:
            return
        created = self._client.put(
            f"/collections/{self.collection}",
            json={"vectors": {"size": self.dim, "distance": "Cosine"}},
        )
        if created.status_code >= 400:
            raise RuntimeError(f"Qdrant collection create failed: {created.text[:200]}")

    def upsert(self, chunks: list[Chunk]) -> None:
        if not chunks:
            return
        points = []
        for chunk in chunks:
            points.append(
                {
                    "id": _point_id(chunk.chunk_id),
                    "vector": [float(value) for value in chunk.embedding.tolist()],
                    "payload": {
                        "chunk_id": chunk.chunk_id,
                        "document_id": chunk.document_id,
                        "collection": chunk.collection,
                        "text": chunk.text,
                        "acl_groups": sorted(chunk.acl_groups),
                        "metadata": chunk.metadata,
                    },
                }
            )
        response = self._client.put(
            f"/collections/{self.collection}/points?wait=true",
            json={"points": points},
        )
        if response.status_code >= 400:
            raise RuntimeError(f"Qdrant upsert failed: {response.text[:200]}")

    def search(
        self,
        embedding: np.ndarray,
        k: int,
        *,
        acl_groups: set[str] | None = None,
        collections: set[str] | None = None,
    ) -> list[tuple[Chunk, float]]:
        payload: dict[str, Any] = {
            "vector": [float(value) for value in embedding.tolist()],
            "limit": k,
            "with_payload": True,
            "with_vector": True,
        }
        query_filter = _qdrant_filter(acl_groups, collections)
        if query_filter:
            payload["filter"] = query_filter
        response = self._client.post(
            f"/collections/{self.collection}/points/search",
            json=payload,
        )
        if response.status_code >= 400:
            raise RuntimeError(f"Qdrant search failed: {response.text[:200]}")
        hits = []
        for item in response.json().get("result") or []:
            chunk = _chunk_from_payload(item.get("payload") or {}, item.get("vector"))
            hits.append((chunk, float(item.get("score") or 0.0)))
        return hits

    def all_chunks(self) -> list[Chunk]:
        chunks: list[Chunk] = []
        offset: Any = None
        while True:
            body: dict[str, Any] = {"limit": 256, "with_payload": True, "with_vector": True}
            if offset is not None:
                body["offset"] = offset
            response = self._client.post(
                f"/collections/{self.collection}/points/scroll",
                json=body,
            )
            if response.status_code >= 400:
                raise RuntimeError(f"Qdrant scroll failed: {response.text[:200]}")
            result = response.json().get("result") or {}
            for item in result.get("points") or []:
                chunks.append(_chunk_from_payload(item.get("payload") or {}, item.get("vector")))
            offset = result.get("next_page_offset")
            if offset is None:
                break
        return chunks

    def delete(self, chunk_ids: list[str]) -> None:
        if not chunk_ids:
            return
        response = self._client.post(
            f"/collections/{self.collection}/points/delete?wait=true",
            json={"points": [_point_id(chunk_id) for chunk_id in chunk_ids]},
        )
        if response.status_code >= 400:
            raise RuntimeError(f"Qdrant delete failed: {response.text[:200]}")


def _qdrant_filter(
    acl_groups: set[str] | None,
    collections: set[str] | None,
) -> dict[str, Any] | None:
    must: list[dict[str, Any]] = []
    if collections:
        must.append({"key": "collection", "match": {"any": sorted(collections)}})
    if acl_groups:
        must.append({"key": "acl_groups", "match": {"any": sorted(acl_groups)}})
    if not must:
        return None
    return {"must": must}


class SqlConnection(Protocol):
    def execute(self, sql: str, params: tuple[Any, ...] | None = None) -> Any: ...

    def fetchall(self, sql: str, params: tuple[Any, ...] | None = None) -> list[Any]: ...

    def commit(self) -> None: ...


class _PsycopgConnection:
    def __init__(self, dsn: str) -> None:
        import psycopg

        self._conn = psycopg.connect(dsn)

    def execute(self, sql: str, params: tuple[Any, ...] | None = None) -> Any:
        with self._conn.cursor() as cursor:
            cursor.execute(sql, params)
        return None

    def fetchall(self, sql: str, params: tuple[Any, ...] | None = None) -> list[Any]:
        with self._conn.cursor() as cursor:
            cursor.execute(sql, params)
            return list(cursor.fetchall())

    def commit(self) -> None:
        self._conn.commit()


def _vector_literal(embedding: np.ndarray) -> str:
    return "[" + ",".join(f"{float(value):.8f}" for value in embedding.tolist()) + "]"


class PgVectorStore(VectorStore):
    """PostgreSQL/pgvector adapter using parameterized SQL."""

    def __init__(
        self,
        dsn: str,
        *,
        dim: int = EMBED_DIM,
        connection: SqlConnection | None = None,
    ) -> None:
        self.dsn = dsn
        self.dim = dim
        self._conn = connection or _PsycopgConnection(dsn)
        self.ensure_schema()

    def ping(self) -> None:
        self._conn.execute("SELECT 1")

    def ensure_schema(self) -> None:
        self._conn.execute("CREATE EXTENSION IF NOT EXISTS vector")
        self._conn.execute(
            f"""
            CREATE TABLE IF NOT EXISTS rag_chunks (
                chunk_id TEXT PRIMARY KEY,
                document_id TEXT NOT NULL,
                collection TEXT NOT NULL,
                text TEXT NOT NULL,
                acl_groups TEXT[] NOT NULL,
                embedding vector({self.dim}) NOT NULL,
                metadata JSONB NOT NULL DEFAULT '{{}}'::jsonb
            )
            """
        )
        self._conn.commit()

    def upsert(self, chunks: list[Chunk]) -> None:
        for chunk in chunks:
            self._conn.execute(
                """
                INSERT INTO rag_chunks (
                    chunk_id, document_id, collection, text, acl_groups, embedding, metadata
                ) VALUES (%s, %s, %s, %s, %s, %s::vector, %s::jsonb)
                ON CONFLICT (chunk_id) DO UPDATE SET
                    document_id = EXCLUDED.document_id,
                    collection = EXCLUDED.collection,
                    text = EXCLUDED.text,
                    acl_groups = EXCLUDED.acl_groups,
                    embedding = EXCLUDED.embedding,
                    metadata = EXCLUDED.metadata
                """,
                (
                    chunk.chunk_id,
                    chunk.document_id,
                    chunk.collection,
                    chunk.text,
                    sorted(chunk.acl_groups),
                    _vector_literal(chunk.embedding),
                    json.dumps(chunk.metadata),
                ),
            )
        self._conn.commit()

    def search(
        self,
        embedding: np.ndarray,
        k: int,
        *,
        acl_groups: set[str] | None = None,
        collections: set[str] | None = None,
    ) -> list[tuple[Chunk, float]]:
        clauses = ["TRUE"]
        vector = _vector_literal(embedding)
        params: list[Any] = [vector]
        if collections:
            clauses.append("collection = ANY(%s)")
            params.append(sorted(collections))
        if acl_groups:
            clauses.append("acl_groups && %s")
            params.append(sorted(acl_groups))
        params.extend([vector, k])
        rows = self._conn.fetchall(
            f"""
            SELECT chunk_id, document_id, collection, text, acl_groups, embedding, metadata,
                   1 - (embedding <=> %s::vector) AS score
            FROM rag_chunks
            WHERE {' AND '.join(clauses)}
            ORDER BY embedding <=> %s::vector
            LIMIT %s
            """,
            tuple(params),
        )
        hits: list[tuple[Chunk, float]] = []
        for row in rows:
            hits.append((_row_to_chunk(row), float(row[7])))
        return hits

    def all_chunks(self) -> list[Chunk]:
        rows = self._conn.fetchall(
            """
            SELECT chunk_id, document_id, collection, text, acl_groups, embedding, metadata
            FROM rag_chunks
            """
        )
        return [_row_to_chunk(row) for row in rows]

    def delete(self, chunk_ids: list[str]) -> None:
        if not chunk_ids:
            return
        self._conn.execute("DELETE FROM rag_chunks WHERE chunk_id = ANY(%s)", (chunk_ids,))
        self._conn.commit()


def _row_to_chunk(row: Any) -> Chunk:
    embedding_raw = row[5]
    if isinstance(embedding_raw, str):
        values = json.loads(embedding_raw.replace("(", "[").replace(")", "]"))
        embedding = np.asarray(values, dtype=np.float32)
    else:
        embedding = np.asarray(list(embedding_raw), dtype=np.float32)
    metadata = row[6] or {}
    if isinstance(metadata, str):
        metadata = json.loads(metadata)
    return Chunk(
        chunk_id=str(row[0]),
        document_id=str(row[1]),
        collection=str(row[2]),
        text=str(row[3]),
        acl_groups=set(row[4] or []),
        embedding=embedding,
        metadata=dict(metadata),
    )


def build_vector_store(
    qdrant_url: str | None = None,
    pgvector_dsn: str | None = None,
    *,
    strict: bool = False,
) -> VectorStore:
    if qdrant_url:
        try:
            store = QdrantStore(qdrant_url)
            store.ping()
            return store
        except Exception:
            if strict:
                raise
    if pgvector_dsn:
        try:
            store = PgVectorStore(pgvector_dsn)
            store.ping()
            return store
        except Exception:
            if strict:
                raise
    return InMemoryVectorStore()
