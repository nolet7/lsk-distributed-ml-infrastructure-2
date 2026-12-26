"""Permission-aware hybrid lexical + vector retrieval."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

from services.agent_runtime.vectorstore import Chunk, InMemoryVectorStore, VectorStore
from services.common.embeddings import bm25_score, hashing_embed, tokenize
from services.common.identity import Principal
from services.common.rbac import allowed_collections
from services.common.telemetry import span


class PermissionAwareRAG:
    def __init__(self, store: VectorStore | None = None) -> None:
        self.store = store or InMemoryVectorStore()

    def ingest_documents(self, documents: list[dict[str, Any]]) -> int:
        chunks: list[Chunk] = []
        for doc in documents:
            text = " ".join(str(doc["text"]).split())
            chunk = Chunk(
                chunk_id=f"{doc['id']}::0",
                document_id=doc["id"],
                collection=doc["collection"],
                text=text,
                acl_groups=set(doc["acl_groups"]),
                embedding=hashing_embed(text),
                metadata={"title": doc.get("title", doc["id"])},
            )
            chunks.append(chunk)
        self.store.upsert(chunks)
        return len(chunks)

    def load_seed(self, path: Path) -> int:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        return self.ingest_documents(raw["documents"])

    def retrieve(
        self,
        query: str,
        principal: Principal,
        policy: Any,
        k: int = 3,
    ) -> list[dict[str, Any]]:
        with span("rag.retrieve", subject=principal.subject):
            allowed_groups = set(principal.groups)
            allowed_cols = allowed_collections(policy, principal)
            visible = [
                chunk
                for chunk in self.store.all_chunks()
                if chunk.collection in allowed_cols
                and chunk.acl_groups.intersection(allowed_groups)
            ]
            if not visible:
                return []
            query_tokens = tokenize(query)
            df: dict[str, int] = {}
            tokenized = {chunk.chunk_id: tokenize(chunk.text) for chunk in visible}
            for tokens in tokenized.values():
                for term in set(tokens):
                    df[term] = df.get(term, 0) + 1
            avgdl = sum(len(tokens) for tokens in tokenized.values()) / len(visible)
            query_vec = hashing_embed(query)
            lexical_rank = sorted(
                visible,
                key=lambda chunk: bm25_score(
                    query_tokens, tokenized[chunk.chunk_id], df, len(visible), avgdl
                ),
                reverse=True,
            )
            visible_ids = {chunk.chunk_id for chunk in visible}
            vector_hits = [
                chunk
                for chunk, _score in self.store.search(
                    query_vec,
                    k=max(k * 3, 6),
                    acl_groups=allowed_groups,
                    collections=allowed_cols,
                )
                if chunk.chunk_id in visible_ids
            ]
            # Reciprocal rank fusion
            scores: dict[str, float] = {}
            by_id = {chunk.chunk_id: chunk for chunk in visible}
            for rank, chunk in enumerate(lexical_rank, start=1):
                scores[chunk.chunk_id] = scores.get(chunk.chunk_id, 0.0) + 1.0 / (60 + rank)
            for rank, chunk in enumerate(vector_hits, start=1):
                if chunk.chunk_id in by_id:
                    scores[chunk.chunk_id] = scores.get(chunk.chunk_id, 0.0) + 1.0 / (60 + rank)
            ordered = sorted(scores.items(), key=lambda item: item[1], reverse=True)[:k]
            results = []
            for chunk_id, score in ordered:
                chunk = by_id[chunk_id]
                results.append(
                    {
                        "chunk_id": chunk.chunk_id,
                        "document_id": chunk.document_id,
                        "collection": chunk.collection,
                        "title": chunk.metadata.get("title"),
                        "text": chunk.text,
                        "score": round(score, 6),
                    }
                )
            return results
