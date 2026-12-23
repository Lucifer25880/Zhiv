import json
from unittest.mock import AsyncMock

import httpx
import pytest
from openai import AsyncOpenAI

from zhivai.embedding.openai_provider import OpenAIEmbeddingProvider
from zhivai.embedding.service import EmbeddingConfig, EmbeddingService, cache_key
from zhivai.embedding.vectors import cosine, dot, euclidean, normalize


def test_vector_math_and_rankings() -> None:
    query = (1.0, 0.0)
    a, b = (2.0, 4.0), (1.0, 0.0)
    assert dot(query, a) > dot(query, b)
    assert cosine(query, a) < cosine(query, b)
    assert euclidean(normalize(query), normalize(a)) > euclidean(normalize(query), normalize(b))
    assert normalize((3.0, 4.0)) == pytest.approx((0.6, 0.8))
    assert cosine((1e300, 1e300), (1e300, 1e300)) == pytest.approx(1)
    for invalid in ((), (0.0, 0.0), (float("nan"), 1.0)):
        with pytest.raises(ValueError):
            normalize(invalid)
    with pytest.raises(ValueError):
        dot((1.0,), (1.0, 2.0))


def test_keys_distinguish_models_dimensions_versions_roles_and_exact_text() -> None:
    config = EmbeddingConfig("model", 2, query_prefix="Q: ")
    key = cache_key("a b", config, "document")
    assert key != cache_key("a  b", config, "document")
    assert key != cache_key("a b", config, "query")
    for other in (
        EmbeddingConfig("other", 2),
        EmbeddingConfig("model", 3),
        EmbeddingConfig("model", 2, "v2"),
        EmbeddingConfig("model", 2, query_prefix="query: "),
    ):
        assert key != cache_key("a b", other, "document")


async def test_batch_cache_prefixes_and_input_order(caplog: pytest.LogCaptureFixture) -> None:
    config = EmbeddingConfig("model", 2, query_prefix="Q: ", document_prefix="D: ")
    provider = AsyncMock()
    provider.embed.side_effect = [[[3.0, 4.0], [0.0, 1.0]], [[1.0, 0.0]], [[2.0, 0.0]]]
    service = EmbeddingService(provider, config, batch_size=2, cache_size=3)
    with caplog.at_level("INFO"):
        first = await service.embed_batch(["甲", "乙", "甲", "丙"])
        second = await service.embed_batch(["乙", "甲"])
    assert first.vectors[0] == first.vectors[2] == second.vectors[1]
    assert first.vectors[1] == second.vectors[0]
    assert first.config == config and first.normalized
    assert provider.embed.await_args_list[0].args == (["D: 甲", "D: 乙"],)
    assert provider.embed.await_args_list[1].args == (["D: 丙"],)
    assert "cache_hit_rate=1.000" in caplog.text
    await service.embed_batch(["甲"], role="query")
    assert provider.embed.await_args_list[2].args == (["Q: 甲"],)


async def test_bad_response_does_not_cache_partial_batch() -> None:
    provider = AsyncMock()
    provider.embed.side_effect = [[[1.0, 0.0]], [[1.0]], [[0.0, 1.0]]]
    service = EmbeddingService(provider, EmbeddingConfig("model", 2), batch_size=1)
    with pytest.raises(ValueError, match="维度"):
        await service.embed_batch(["甲", "乙"])
    result = await service.embed_batch(["甲"])
    assert result.vectors == ((0.0, 1.0),)
    assert provider.embed.await_count == 3
    with pytest.raises(ValueError):
        await service.embed_batch([" "])


@pytest.mark.parametrize("request_dimensions", [True, False])
async def test_openai_embedding_adapter(request_dimensions: bool) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        assert request.url.path == "/v1/embeddings"
        assert payload["input"] == ["甲", "乙"]
        assert ("dimensions" in payload) is request_dimensions
        return httpx.Response(
            200,
            json={
                "object": "list",
                "model": "model",
                "usage": {"prompt_tokens": 2, "total_tokens": 2},
                "data": [
                    {"object": "embedding", "index": 1, "embedding": [0.0, 4.0]},
                    {"object": "embedding", "index": 0, "embedding": [3.0, 0.0]},
                ],
            },
        )

    async with AsyncOpenAI(
        api_key="test-key",
        base_url="https://example.test/v1",
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    ) as client:
        config = EmbeddingConfig("model", 2)
        provider = OpenAIEmbeddingProvider(client, config, request_dimensions=request_dimensions)
        result = await EmbeddingService(provider, config).embed_batch(["甲", "乙"])
        assert result.vectors == ((1.0, 0.0), (0.0, 1.0))
