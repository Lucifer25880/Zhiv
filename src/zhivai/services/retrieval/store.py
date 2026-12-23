"""基于归一化向量的检索契约及本地精确实现。"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from math import isclose
from typing import Annotated, Literal, Protocol

import numpy as np
from pydantic import BaseModel, ConfigDict, StringConstraints, field_validator

from zhivai.embedding.service import EmbeddingConfig, EmbeddingResult
from zhivai.embedding.vectors import Vector, dot

NonEmpty = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
FilterField = Literal["tenant_id", "doc_id", "version", "device_model"]


class Chunk(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    chunk_id: NonEmpty
    doc_id: NonEmpty
    tenant_id: NonEmpty
    version: NonEmpty
    device_model: str = ""
    text: str

    @field_validator("text")
    @classmethod
    def validate_text(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("切片内容不能为空")
        return value


class Hit(Chunk):
    score: float


class VectorStore(Protocol):
    config: EmbeddingConfig

    async def upsert(self, chunks: Sequence[Chunk], embeddings: EmbeddingResult) -> None: ...

    async def search(
        self, query: EmbeddingResult, k: int = 10, filters: Mapping[FilterField, str] | None = None
    ) -> list[Hit]: ...

    async def delete(self, chunk_ids: Sequence[str]) -> None: ...


@dataclass(frozen=True, slots=True)
class _Entry:
    chunk: Chunk
    vector: Vector


class FlatVectorStore:
    """进程内精确余弦检索，先过滤后排序。"""

    def __init__(self, config: EmbeddingConfig) -> None:
        self.config = config
        self._entries: dict[str, _Entry] = {}

    def _validate(self, result: EmbeddingResult, role: Literal["query", "document"]) -> None:
        if result.config != self.config or not result.normalized or result.role != role:
            raise ValueError("向量模型、版本、维度、前缀、角色或归一化配置与索引不一致")
        for vector in result.vectors:
            if len(vector) != self.config.dimensions or not isclose(dot(vector, vector), 1.0, abs_tol=1e-6):
                raise ValueError("索引要求指定维度的单位向量")

    async def upsert(self, chunks: Sequence[Chunk], embeddings: EmbeddingResult) -> None:
        self._validate(embeddings, "document")
        if len(chunks) != len(embeddings.vectors) or len({chunk.chunk_id for chunk in chunks}) != len(chunks):
            raise ValueError("切片数量与向量不符或切片 ID 重复")
        if any(
            chunk.chunk_id in self._entries
            and self._entries[chunk.chunk_id].chunk.tenant_id != chunk.tenant_id
            for chunk in chunks
        ):
            raise ValueError("切片 ID 已被其他租户占用")
        entries = {
            chunk.chunk_id: _Entry(chunk, vector)
            for chunk, vector in zip(chunks, embeddings.vectors, strict=True)
        }
        self._entries.update(entries)

    async def search(
        self, query: EmbeddingResult, k: int = 10, filters: Mapping[FilterField, str] | None = None
    ) -> list[Hit]:
        self._validate(query, "query")
        if k < 1 or len(query.vectors) != 1:
            raise ValueError("检索需要一个查询向量和正整数 k")
        conditions = filters or {}
        if conditions.keys() - {"tenant_id", "doc_id", "version", "device_model"}:
            raise ValueError("不支持的检索过滤字段")
        candidates = [
            entry
            for entry in self._entries.values()
            if all(getattr(entry.chunk, name) == value for name, value in conditions.items())
        ]
        if not candidates:
            return []
        # 预先以业务 ID 排序，平分时保持稳定顺序。
        candidates.sort(key=lambda entry: entry.chunk.chunk_id)
        matrix = np.asarray([entry.vector for entry in candidates], dtype=np.float64)
        scores = np.clip(matrix @ np.asarray(query.vectors[0], dtype=np.float64), -1.0, 1.0)
        indices = np.argsort(-scores, kind="stable")[:k]
        return [Hit(**candidates[index].chunk.model_dump(), score=float(scores[index])) for index in indices]

    async def delete(self, chunk_ids: Sequence[str]) -> None:
        for chunk_id in chunk_ids:
            self._entries.pop(chunk_id, None)
