"""测试向量服务的中英文语义相似度与缓存。"""

import asyncio
import json
import logging
from dataclasses import asdict

from openai import AsyncOpenAI

from zhivai.core.settings import Settings, get_settings
from zhivai.embedding.openai_provider import OpenAIEmbeddingProvider
from zhivai.embedding.service import EmbeddingConfig, EmbeddingService
from zhivai.embedding.vectors import cosine

DOCUMENTS = (
    "轴承滚道磨损导致振动升高",
    "泵入口压力不足导致气蚀",
    "电机绕组短路",
    "The bearing race is worn",
    "Motor winding insulation failure",
)
QUERIES = (
    "滚动轴承有磨损",
    "电机绝缘故障",
    "入口气蚀",
    "bearing wear",
    "pump cavitation",
    "motor winding failure",
)


async def run(settings: Settings) -> dict[str, object]:
    if not settings.embedding_model or not settings.embedding_base_url or not settings.embedding_api_key:
        raise ValueError("请配置 EMBEDDING_MODEL、EMBEDDING_BASE_URL 和 EMBEDDING_API_KEY")
    config = EmbeddingConfig(
        settings.embedding_model,
        settings.embedding_dimensions,
        settings.embedding_revision,
        settings.embedding_query_prefix,
        settings.embedding_document_prefix,
    )
    async with AsyncOpenAI(
        base_url=settings.embedding_base_url,
        api_key=settings.embedding_api_key.get_secret_value(),
        max_retries=2,
        timeout=30,
    ) as client:
        service = EmbeddingService(
            OpenAIEmbeddingProvider(client, config, request_dimensions=settings.embedding_request_dimensions),
            config,
            batch_size=settings.embedding_batch_size,
            cache_size=settings.embedding_cache_size,
        )
        documents = await service.embed_batch(DOCUMENTS)
        queries = await service.embed_batch(QUERIES, role="query")
        await service.embed_batch(DOCUMENTS)
    return {
        "config": asdict(config),
        "documents": DOCUMENTS,
        "document_cosine_matrix": [
            [round(cosine(a, b), 4) for b in documents.vectors] for a in documents.vectors
        ],
        "queries": [
            {
                "text": text,
                "ranking": [
                    {"document": doc, "score": round(score, 4)}
                    for score, doc in sorted(
                        [
                            (cosine(query, vector), doc)
                            for doc, vector in zip(DOCUMENTS, documents.vectors, strict=True)
                        ],
                        reverse=True,
                    )
                ],
            }
            for text, query in zip(QUERIES, queries.vectors, strict=True)
        ],
    }


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    print(json.dumps(asyncio.run(run(get_settings())), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
