"""OpenAI Embeddings 兼容协议适配器。"""

from collections.abc import Sequence

from openai import AsyncOpenAI

from zhivai.embedding.service import EmbeddingConfig


class OpenAIEmbeddingProvider:
    def __init__(
        self, client: AsyncOpenAI, config: EmbeddingConfig, *, request_dimensions: bool = True
    ) -> None:
        self.client = client
        self.config = config
        self.request_dimensions = request_dimensions

    async def embed(self, texts: Sequence[str]) -> list[list[float]]:
        if self.request_dimensions:
            response = await self.client.embeddings.create(
                model=self.config.model,
                input=list(texts),
                encoding_format="float",
                dimensions=self.config.dimensions,
            )
        else:
            response = await self.client.embeddings.create(
                model=self.config.model, input=list(texts), encoding_format="float"
            )
        ordered = sorted(response.data, key=lambda item: item.index)
        if [item.index for item in ordered] != list(range(len(texts))):
            raise ValueError("Embedding 响应索引不完整或重复")
        return [item.embedding for item in ordered]
