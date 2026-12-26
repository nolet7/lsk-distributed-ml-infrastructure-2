import fakeredis
import httpx
import numpy as np
from services.agent_runtime.vectorstore import (
    Chunk,
    InMemoryVectorStore,
    PgVectorStore,
    QdrantStore,
    build_vector_store,
)
from services.common.cache import RedisCacheBackend, ResponseCache, build_cache_backend
from services.common.embeddings import hashing_embed

from tests.fakes import FakePgConnection, FakeQdrant


def _chunk(chunk_id: str, collection: str, text: str, groups: set[str]) -> Chunk:
    return Chunk(
        chunk_id=chunk_id,
        document_id=chunk_id.split("::")[0],
        collection=collection,
        text=text,
        acl_groups=groups,
        embedding=hashing_embed(text),
        metadata={"title": chunk_id},
    )


def test_factory_falls_back_to_memory_without_urls() -> None:
    store = build_vector_store(None, None)
    assert isinstance(store, InMemoryVectorStore)


def test_qdrant_crud_and_acl_filtered_search() -> None:
    fake = FakeQdrant()
    transport = httpx.MockTransport(fake.handler)
    client = httpx.Client(transport=transport, base_url="http://qdrant.test")
    store = QdrantStore("http://qdrant.test", client=client)
    finance = _chunk("fin::0", "finance", "invoice INV-1001 payment release", {"finance"})
    hr = _chunk("hr::0", "hr", "parental leave policy", {"hr"})
    store.upsert([finance, hr])
    assert {chunk.chunk_id for chunk in store.all_chunks()} == {"fin::0", "hr::0"}
    hits = store.search(
        hashing_embed("invoice INV-1001"),
        k=3,
        acl_groups={"finance"},
        collections={"finance", "public"},
    )
    assert hits
    assert hits[0][0].chunk_id == "fin::0"
    store.delete(["hr::0"])
    remaining = {chunk.chunk_id for chunk in store.all_chunks()}
    assert remaining == {"fin::0"}


def test_pgvector_crud_and_acl_filtered_search() -> None:
    store = PgVectorStore("postgresql://unused", connection=FakePgConnection())
    finance = _chunk("fin::0", "finance", "invoice INV-1001 payment release", {"finance"})
    hr = _chunk("hr::0", "hr", "parental leave policy", {"hr"})
    store.upsert([finance, hr])
    assert len(store.all_chunks()) == 2
    hits = store.search(
        hashing_embed("invoice INV-1001"),
        k=3,
        acl_groups={"finance"},
        collections={"finance"},
    )
    assert [chunk.chunk_id for chunk, _score in hits] == ["fin::0"]
    store.delete(["fin::0"])
    assert [chunk.chunk_id for chunk in store.all_chunks()] == ["hr::0"]


def test_inmemory_acl_filter() -> None:
    store = InMemoryVectorStore()
    store.upsert(
        [
            _chunk("fin::0", "finance", "invoice INV-1001", {"finance"}),
            _chunk("hr::0", "hr", "leave policy", {"hr"}),
        ]
    )
    hits = store.search(hashing_embed("invoice"), k=5, acl_groups={"hr"}, collections={"hr"})
    assert [chunk.chunk_id for chunk, _ in hits] == ["hr::0"]


def test_redis_cache_persists_exact_and_semantic_entries() -> None:
    redis_client = fakeredis.FakeRedis(decode_responses=True)
    backend = RedisCacheBackend(client=redis_client)
    cache = ResponseCache(backend, ttl_s=60, semantic_threshold=0.5)
    messages = [{"role": "user", "content": "cache this invoice summary"}]
    payload = {"id": "cached", "choices": [{"message": {"content": "ok"}}]}
    cache.store("mock-chat", messages, "vk-platform-admin", payload, {"temperature": 0.0})
    exact = cache.lookup("mock-chat", messages, "vk-platform-admin", {"temperature": 0.0})
    assert exact.hit is True
    assert exact.kind == "exact"

    restored = ResponseCache(backend, ttl_s=60, semantic_threshold=0.5)
    near = [{"role": "user", "content": "cache this invoice summary"}]
    semantic = restored.lookup("mock-chat", near, "vk-platform-admin", {"temperature": 0.0})
    assert semantic.hit is True
    keys = backend.keys()
    assert any(key.startswith("gcp:cache:exact:") for key in keys)
    assert "gcp:cache:semantic:index" in keys


def test_memory_backend_when_redis_unconfigured() -> None:
    backend = build_cache_backend(None)
    cache = ResponseCache(backend)
    messages = [{"role": "user", "content": "hello"}]
    cache.store("mock-chat", messages, "k", {"ok": True})
    lookup = cache.lookup("mock-chat", messages, "k")
    assert lookup.hit is True
    assert isinstance(hashing_embed("hello"), np.ndarray)
