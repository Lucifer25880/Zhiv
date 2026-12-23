"""批量编码、规范化、缓存与可追溯元数据。"""

import json
import logging
from collections import OrderedDict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256
from time import perf_counter
from typing import Literal, Protocol

from zhivai.embedding.vectors import Vector, normalize

logger = logging.getLogger(__name__)

EmbeddingRole = Literal["query", "document"]


@dataclass(frozen=True, slots=True)
class EmbeddingConfig:
    model: str
    dimensions: int
    revision: str = "v1"
    query_prefix: str = ""
    document_prefix: str = ""

    def __post_init__(self) -> None:
        if not self.model.strip() or not self.revision.strip() or self.dimensions < 1:
            raise ValueError("Embedding 需要模型名、版本及正整数维度")


@dataclass(frozen=True, slots=True)
class EmbeddingResult:
    config: EmbeddingConfig
    role: EmbeddingRole
    vectors: tuple[Vector, ...]
    created_at: datetime
    normalized: bool = True


class EmbeddingProvider(Protocol):
    async def embed(self, texts: Sequence[str]) -> Sequence[Sequence[float]]: ...


def cache_key(text: str, config: EmbeddingConfig, role: EmbeddingRole) -> str:
    payload = json.dumps(
        [
            config.model,
            config.revision,
            config.dimensions,
            config.query_prefix,
            config.document_prefix,
            role,
            text,
        ],
        ensure_ascii=False,
    )
    return sha256(payload.encode()).hexdigest()


class EmbeddingService:
    def __init__(
        self,
        provider: EmbeddingProvider,
        config: EmbeddingConfig,
        *,
        batch_size: int = 32,
        cache_size: int = 1024,
    ) -> None:
        if batch_size < 1 or cache_size < 0:
            raise ValueError("编码批次或缓存容量无效")
        self.provider = provider
        self.config = config
        self.batch_size = batch_size
        self.cache_size = cache_size
        self._cache: OrderedDict[str, Vector] = OrderedDict()

    async def embed_batch(self, texts: Sequence[str], *, role: EmbeddingRole = "document") -> EmbeddingResult:
        if not texts or any(not text.strip() for text in texts):
            raise ValueError("编码文本必须非空")
        if role not in ("query", "document"):
            raise ValueError("编码角色无效")
        start = perf_counter()
        prefix = self.config.query_prefix if role == "query" else self.config.document_prefix
        # 保留原有空白、代码缩进及标点，缓存与实际输入一一对应。
        keys = [cache_key(text, self.config, role) for text in texts]
        resolved: dict[str, Vector] = {}
        pending: dict[str, str] = {}
        hits = 0
        for key, text in zip(keys, texts, strict=True):
            if key in self._cache:
                resolved[key] = self._cache[key]
                self._cache.move_to_end(key)
                hits += 1
            else:
                pending[key] = prefix + text
        missing = list(pending)
        for offset in range(0, len(missing), self.batch_size):
            batch = missing[offset : offset + self.batch_size]
            raw = await self.provider.embed([pending[key] for key in batch])
            if len(raw) != len(batch) or any(len(vector) != self.config.dimensions for vector in raw):
                raise ValueError("Embedding 响应数量或维度与配置不符")
            resolved.update(zip(batch, (normalize(vector) for vector in raw), strict=True))
        for key in missing:
            if self.cache_size:
                self._cache[key] = resolved[key]
                self._cache.move_to_end(key)
                while len(self._cache) > self.cache_size:
                    self._cache.popitem(last=False)
        logger.info(
            "embedding_model=%s revision=%s role=%s cache_hits=%d "
            "cache_hit_rate=%.3f avg_dimensions=%d elapsed_ms=%.2f",
            self.config.model,
            self.config.revision,
            role,
            hits,
            hits / len(texts),
            self.config.dimensions,
            (perf_counter() - start) * 1000,
        )
        return EmbeddingResult(self.config, role, tuple(resolved[key] for key in keys), datetime.now(UTC))
