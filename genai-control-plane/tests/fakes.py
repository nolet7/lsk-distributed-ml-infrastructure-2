"""In-process fakes for Qdrant HTTP and pgvector SQL contract tests."""

from __future__ import annotations

import json
from typing import Any
from urllib.parse import urlparse

import httpx
import numpy as np
from services.common.embeddings import cosine


class FakeQdrant:
    def __init__(self) -> None:
        self.collections: dict[str, dict[str, Any]] = {}

    def handler(self, request: httpx.Request) -> httpx.Response:
        parsed = urlparse(str(request.url))
        path = parsed.path
        method = request.method.upper()
        parts = [item for item in path.split("/") if item]
        if method == "GET" and len(parts) == 2 and parts[0] == "collections":
            name = parts[1]
            if name not in self.collections:
                return httpx.Response(404, json={"status": "missing"})
            return httpx.Response(200, json={"result": {"status": "green"}})
        if method == "PUT" and len(parts) == 2 and parts[0] == "collections":
            name = parts[1]
            self.collections[name] = {"points": {}}
            return httpx.Response(200, json={"result": True})
        if method == "PUT" and len(parts) == 3 and parts[2] == "points":
            name = parts[1]
            body = json.loads(request.content.decode() or "{}")
            store = self.collections.setdefault(name, {"points": {}})
            for point in body.get("points") or []:
                store["points"][str(point["id"])] = point
            return httpx.Response(200, json={"result": {"status": "completed"}})
        if method == "POST" and len(parts) == 4 and parts[2] == "points" and parts[3] == "search":
            name = parts[1]
            body = json.loads(request.content.decode() or "{}")
            query = np.asarray(body["vector"], dtype=np.float32)
            hits = []
            for point in self.collections.get(name, {}).get("points", {}).values():
                payload = point.get("payload") or {}
                if not _matches(payload, body.get("filter")):
                    continue
                vector = np.asarray(point.get("vector") or [], dtype=np.float32)
                hits.append(
                    {
                        "id": point["id"],
                        "score": cosine(query, vector),
                        "payload": payload,
                        "vector": point.get("vector"),
                    }
                )
            hits.sort(key=lambda item: item["score"], reverse=True)
            return httpx.Response(200, json={"result": hits[: int(body.get("limit") or 3)]})
        if method == "POST" and len(parts) == 4 and parts[3] == "scroll":
            name = parts[1]
            points = list(self.collections.get(name, {}).get("points", {}).values())
            return httpx.Response(
                200,
                json={"result": {"points": points, "next_page_offset": None}},
            )
        if method == "POST" and len(parts) == 4 and parts[3] == "delete":
            name = parts[1]
            body = json.loads(request.content.decode() or "{}")
            store = self.collections.setdefault(name, {"points": {}})
            for point_id in body.get("points") or []:
                store["points"].pop(str(point_id), None)
            return httpx.Response(200, json={"result": {"status": "completed"}})
        return httpx.Response(404, json={"status": "not found", "path": path})


def _matches(payload: dict[str, Any], query_filter: dict[str, Any] | None) -> bool:
    if not query_filter:
        return True
    for clause in query_filter.get("must") or []:
        key = clause.get("key")
        expected = set((clause.get("match") or {}).get("any") or [])
        value = payload.get(key)
        actual = set(value if isinstance(value, list) else [value])
        if expected and not actual.intersection(expected):
            return False
    return True


class FakePgConnection:
    def __init__(self) -> None:
        self.rows: dict[str, dict[str, Any]] = {}

    def execute(self, sql: str, params: tuple[Any, ...] | None = None) -> None:
        lowered = " ".join(sql.lower().split())
        if lowered.startswith("create "):
            return
        if "insert into rag_chunks" in lowered and params:
            embedding = _parse_vector(params[5])
            metadata = params[6]
            if isinstance(metadata, str):
                metadata = json.loads(metadata)
            self.rows[str(params[0])] = {
                "chunk_id": params[0],
                "document_id": params[1],
                "collection": params[2],
                "text": params[3],
                "acl_groups": list(params[4]),
                "embedding": embedding,
                "metadata": metadata,
            }
            return
        if lowered.startswith("delete from rag_chunks") and params:
            for chunk_id in params[0]:
                self.rows.pop(str(chunk_id), None)

    def fetchall(self, sql: str, params: tuple[Any, ...] | None = None) -> list[tuple[Any, ...]]:
        lowered = " ".join(sql.lower().split())
        rows = list(self.rows.values())
        if "limit" in lowered and params:
            query = _parse_vector(params[0])
            collections = None
            acl_groups = None
            index = 1
            if "collection = any" in lowered:
                collections = set(params[index])
                index += 1
            if "acl_groups &&" in lowered:
                acl_groups = set(params[index])
                index += 1
            limit = int(params[-1])
            scored = []
            for row in rows:
                if collections and row["collection"] not in collections:
                    continue
                if acl_groups and not set(row["acl_groups"]).intersection(acl_groups):
                    continue
                score = cosine(query, row["embedding"])
                scored.append((row, score))
            scored.sort(key=lambda item: item[1], reverse=True)
            return [_row_tuple(row, score) for row, score in scored[:limit]]
        return [_row_tuple(row) for row in rows]

    def commit(self) -> None:
        return None


def _parse_vector(value: Any) -> np.ndarray:
    if isinstance(value, str):
        return np.asarray(json.loads(value), dtype=np.float32)
    return np.asarray(value, dtype=np.float32)


def _row_tuple(row: dict[str, Any], score: float | None = None) -> tuple[Any, ...]:
    payload = (
        row["chunk_id"],
        row["document_id"],
        row["collection"],
        row["text"],
        row["acl_groups"],
        row["embedding"].tolist(),
        row["metadata"],
    )
    if score is None:
        return payload
    return (*payload, score)
