"""组合文本编码与向量检索，供上层知识库使用。"""

from collections.abc import Mapping, Sequence

from zhivai.embedding.service import EmbeddingService
from zhivai.services.retrieval.store import Chunk, FilterField, Hit, VectorStore


class RetrievalService:
    def __init__(self, encoder: EmbeddingService, store: VectorStore) -> None:
        if encoder.config != store.config:
            raise ValueError("编码器与向量索引配置不一致")
        self.encoder = encoder
        self.store = store

    async def upsert(self, chunks: Sequence[Chunk]) -> None:
        if chunks:
            embeddings = await self.encoder.embed_batch([chunk.text for chunk in chunks], role="document")
            await self.store.upsert(chunks, embeddings)

    async def search(
        self, query: str, k: int = 10, filters: Mapping[FilterField, str] | None = None
    ) -> list[Hit]:
        embedding = await self.encoder.embed_batch([query], role="query")
        return await self.store.search(embedding, k, filters)
