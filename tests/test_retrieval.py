from dataclasses import replace
from datetime import UTC, datetime
from unittest.mock import AsyncMock

import pytest

from zhivai.embedding.service import EmbeddingConfig, EmbeddingResult, EmbeddingService
from zhivai.services.retrieval.service import RetrievalService
from zhivai.services.retrieval.store import Chunk, FlatVectorStore

CONFIG = EmbeddingConfig("test-model", 2)


def chunk(chunk_id: str, model: str = "P-300", tenant: str = "tenant-a") -> Chunk:
    return Chunk(
        chunk_id=chunk_id,
        doc_id="manual",
        tenant_id=tenant,
        version="v1",
        device_model=model,
        text=f"维修资料 {chunk_id}",
    )


async def test_search_prefilters_and_handles_stable_ids() -> None:
    store = FlatVectorStore(CONFIG)
    documents = EmbeddingResult(CONFIG, "document", ((1.0, 0.0), (0.0, 1.0), (0.0, 1.0)), datetime.now(UTC))
    await store.upsert([chunk("a", "P-200"), chunk("c"), chunk("b")], documents)
    query = EmbeddingResult(CONFIG, "query", ((1.0, 0.0),), datetime.now(UTC))
    assert [hit.chunk_id for hit in await store.search(query, k=2)] == ["a", "b"]
    hits = await store.search(query, k=2, filters={"device_model": "P-300"})
    assert [hit.chunk_id for hit in hits] == ["b", "c"]
    assert hits[0].text == "维修资料 b"
    updated = chunk("b").model_copy(update={"text": "  保留原文缩进\n"})
    await store.upsert([updated], replace(documents, vectors=((1.0, 0.0),)))
    hit = (await store.search(query, k=1, filters={"device_model": "P-300"}))[0]
    assert hit.score == 1.0 and hit.text == "  保留原文缩进\n"
    await store.delete(["b", "nonexistent"])
    assert [hit.chunk_id for hit in await store.search(query, filters={"device_model": "P-300"})] == ["c"]
    assert await store.search(query, filters={"tenant_id": "absent"}) == []


async def test_store_rejects_mismatched_or_invalid_vectors_atomically() -> None:
    store = FlatVectorStore(CONFIG)
    valid = EmbeddingResult(CONFIG, "document", ((1.0, 0.0),), datetime.now(UTC))
    await store.upsert([chunk("a")], valid)
    for invalid in (
        replace(valid, config=replace(CONFIG, revision="v2")),
        replace(valid, normalized=False),
        replace(valid, vectors=((2.0, 0.0),)),
        replace(valid, vectors=((1.0,),)),
        replace(valid, role="query"),
    ):
        with pytest.raises(ValueError):
            await store.upsert([chunk("b")], invalid)
    with pytest.raises(ValueError):
        await store.upsert([chunk("a", tenant="tenant-b")], valid)
    with pytest.raises(ValueError):
        await store.upsert([chunk("a"), chunk("a")], replace(valid, vectors=((1.0, 0.0), (0.0, 1.0))))
    query = replace(valid, role="query")
    assert [hit.chunk_id for hit in await store.search(query)] == ["a"]
    with pytest.raises(ValueError):
        await store.search(query, k=0)
    with pytest.raises(ValueError):
        await store.search(valid)


async def test_retrieval_service_uses_document_and_query_prefixes() -> None:
    config = replace(CONFIG, document_prefix="D:", query_prefix="Q:")
    provider = AsyncMock()
    provider.embed.side_effect = [[[1.0, 0.0], [0.0, 1.0]], [[1.0, 0.0]]]
    service = RetrievalService(EmbeddingService(provider, config), FlatVectorStore(config))
    await service.upsert([chunk("a"), chunk("b")])
    hits = await service.search("故障", k=1, filters={"tenant_id": "tenant-a"})
    assert hits[0].chunk_id == "a"
    assert provider.embed.await_args_list[0].args == (["D:维修资料 a", "D:维修资料 b"],)
    assert provider.embed.await_args_list[1].args == (["Q:故障"],)
    with pytest.raises(ValueError):
        RetrievalService(EmbeddingService(provider, config), FlatVectorStore(CONFIG))
