import json
from decimal import Decimal

import httpx
import pytest
import tiktoken
from openai import AsyncOpenAI
from pydantic import SecretStr

from zhivai.core.settings import Settings
from zhivai.llm.contracts import LLMProvider, Message, Usage
from zhivai.llm.openai_provider import OpenAIProvider
from zhivai.llm.probe import probe


@pytest.fixture(autouse=True)
def offline_tokenizer(monkeypatch: pytest.MonkeyPatch) -> None:
    encoder = tiktoken.Encoding(
        "test-bytes",
        pat_str=r"(?s).+",
        mergeable_ranks={bytes([i]): i for i in range(256)},
        special_tokens={},
    )
    monkeypatch.setattr("zhivai.core.tokens._encoding", lambda _model: (encoder, True))


def completion_body() -> dict[str, object]:
    return {
        "id": "test-completion",
        "object": "chat.completion",
        "created": 1,
        "model": "actual-model",
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": "需要查询监控系统"},
                "finish_reason": "stop",
            }
        ],
        "usage": {"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120},
    }


def stream_body() -> str:
    common = {"id": "test-stream", "object": "chat.completion.chunk", "created": 1, "model": "actual-model"}
    chunks = [
        {**common, "choices": [{"index": 0, "delta": {"role": "assistant"}, "finish_reason": None}]},
        {**common, "choices": [{"index": 0, "delta": {"content": "需要"}, "finish_reason": None}]},
        {
            **common,
            "choices": [{"index": 0, "delta": {"content": "查询监控系统"}, "finish_reason": "length"}],
        },
        {
            **common,
            "choices": [],
            "usage": {"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120},
        },
    ]
    return "".join(f"data: {json.dumps(chunk)}\n\n" for chunk in chunks) + "data: [DONE]\n\n"


def test_usage_estimate() -> None:
    assert Usage(1_000_000, 500_000).cost_usd(Decimal("1.2"), Decimal("4.0")) == Decimal("3.2")
    assert Usage(100, 20).total_tokens == 120
    with pytest.raises(ValueError):
        Usage(-1, 0)
    with pytest.raises(ValueError):
        Usage(0, 0).cost_usd(Decimal("NaN"), Decimal(0))


async def test_provider_returns_model_usage_and_finish_reason() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        assert request.url.path == "/v1/chat/completions"
        assert payload["model"] == "configured-model" and payload["max_tokens"] == 128
        assert payload["messages"][0]["role"] == "user"
        return httpx.Response(200, json=completion_body())

    http_client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    async with AsyncOpenAI(
        api_key="test-key", base_url="https://example.test/v1", http_client=http_client
    ) as client:
        provider: LLMProvider = OpenAIProvider(client, "configured-model")
        result = await provider.chat([Message("user", "未知设备状态")], max_tokens=128)
        assert result.model == "actual-model"
        assert result.text == "需要查询监控系统"
        assert result.finish_reason == "stop"
        assert result.usage == Usage(100, 20)


@pytest.mark.parametrize("stream_usage", [True, False])
async def test_stream_probe_keeps_final_metadata(monkeypatch: pytest.MonkeyPatch, stream_usage: bool) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        assert payload["stream"] is True
        assert payload["temperature"] == 0.6 and payload["top_p"] == 0.9
        assert "seed" not in payload
        assert (payload.get("stream_options") == {"include_usage": True}) is stream_usage
        return httpx.Response(200, text=stream_body(), headers={"Content-Type": "text/event-stream"})

    def sdk(**options: object) -> AsyncOpenAI:
        return AsyncOpenAI(
            api_key="test-key",
            base_url="https://example.test/v1",
            max_retries=0,
            http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
        )

    monkeypatch.setattr("zhivai.llm.probe.AsyncOpenAI", sdk)
    settings = Settings.model_construct(
        llm_base_url="https://example.test/v1",
        llm_model="configured-model",
        llm_api_key=SecretStr("test-key"),
        llm_stream_usage=stream_usage,
        llm_input_price_usd=Decimal("2"),
        llm_output_price_usd=Decimal("5"),
    )
    result = await probe(settings, "昨天几点发生故障？", stream=True, max_tokens=128)
    assert result["text"] == "需要查询监控系统"
    assert result["finish_reason"] == "length"
    assert result["model"] == "actual-model"
    assert result["prompt_tokens"] == 100 and result["completion_tokens"] == 20
    assert result["estimated_cost_usd"] == "0.0003"
    assert isinstance(result["ttft_ms"], float) and isinstance(result["total_ms"], float)
    assert 0 <= result["ttft_ms"] <= result["total_ms"]


async def test_non_stream_probe_does_not_invent_usage_or_ttft(monkeypatch: pytest.MonkeyPatch) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        assert not payload.get("stream", False)
        assert payload["temperature"] == 0 and payload["frequency_penalty"] == 0
        assert payload["seed"] == 42
        assert payload["messages"][0]["role"] == "system"
        return httpx.Response(200, json={**completion_body(), "usage": None})

    def sdk(**options: object) -> AsyncOpenAI:
        return AsyncOpenAI(
            api_key="test-key",
            base_url="https://example.test/v1",
            http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
        )

    monkeypatch.setattr("zhivai.llm.probe.AsyncOpenAI", sdk)
    settings = Settings.model_construct(
        llm_base_url="https://example.test/v1",
        llm_model="configured-model",
        llm_api_key=SecretStr("test-key"),
    )
    result = await probe(
        settings, "未知设备", stream=False, max_tokens=64, sampling_profile="extract", seed=42
    )
    assert result["sampling_profile"] == "extract" and result["seed"] == 42
    assert result["text"] == "需要查询监控系统"
    assert result["finish_reason"] == "stop"
    assert result["ttft_ms"] is None
    assert result["prompt_tokens"] is None and result["estimated_cost_usd"] is None


async def test_probe_requires_model_configuration() -> None:
    settings = Settings.model_construct(llm_base_url=None, llm_model=None, llm_api_key=None)
    with pytest.raises(ValueError, match="LLM_BASE_URL"):
        await probe(settings, "设备状态", stream=False, max_tokens=64)
