import json
from unittest.mock import AsyncMock

import httpx
import pytest
from openai import AsyncOpenAI

from zhivai.llm.anthropic_tools import AnthropicToolProvider
from zhivai.llm.contracts import Capability, Message
from zhivai.llm.gateway import RetryingToolProvider, model_provider
from zhivai.llm.provider_errors import ProviderError
from zhivai.llm.tool_contracts import ToolCall, ToolDefinition, ToolResultMessage, ToolTurn


@pytest.mark.parametrize(
    ("status", "expected", "attempts"),
    [(429, "rate_limit", 3), (400, "invalid_request", 1), (401, "auth", 1), (503, "overloaded", 3)],
)
async def test_error_classification_and_bounded_retries(status, expected, attempts, monkeypatch):
    calls = 0
    sleep = AsyncMock()
    monkeypatch.setattr("zhivai.llm.gateway.asyncio.sleep", sleep)

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(status, headers={"Retry-After": "1"}, json={"error": {"message": "test"}})

    def factory(**kwargs):
        return AsyncOpenAI(**kwargs, http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))

    async with model_provider("openai", "test-model", "test-key", openai_client=factory) as provider:
        with pytest.raises(ProviderError) as caught:
            await provider.turn([Message("user", "test")], [], choice="none", max_tokens=32)
        assert caught.value.kind == expected
    assert calls == attempts
    assert sleep.await_count == attempts - 1
    if attempts > 1:
        sleep.assert_awaited_with(1)


async def test_capability_and_visible_stream_prevent_retry():
    inner = AsyncMock()
    provider = RetryingToolProvider(inner, "openai", "test-model", Capability(supports_tools=False))
    inner.turn.return_value = ToolTurn("ok", finish_reason="stop")
    await provider.turn(
        [Message("user", "test")], [ToolDefinition("test", "test", {})], choice="auto", max_tokens=32
    )
    assert inner.turn.await_args.args[1] == ()

    async def incomplete(*args, **kwargs):
        provider.visible_delta = True
        raise httpx.ReadTimeout("test")

    inner.turn.reset_mock()
    inner.turn.side_effect = incomplete
    with pytest.raises(ProviderError, match="超时"):
        await provider.turn([Message("user", "test")], [], choice="none", max_tokens=32, stream=True)
    assert inner.turn.await_count == 1


async def test_rate_limit_retry_then_success_and_quota_not_retried(monkeypatch):
    sleep = AsyncMock()
    monkeypatch.setattr("zhivai.llm.gateway.asyncio.sleep", sleep)
    inner = AsyncMock()
    inner.turn.side_effect = [
        ProviderError("rate_limit", status=429, retryable=True, retry_after=1),
        ToolTurn("ok", finish_reason="stop"),
    ]
    provider = RetryingToolProvider(inner, "openai", "test-model", Capability())
    result = await provider.turn([Message("user", "test")], [], choice="none", max_tokens=32)
    assert result.text == "ok" and inner.turn.await_count == 2
    sleep.assert_awaited_once_with(1)

    inner.turn.reset_mock()
    response = httpx.Response(
        429,
        request=httpx.Request("POST", "https://example.test"),
        json={"error": {"code": "insufficient_quota"}},
    )
    inner.turn.side_effect = httpx.HTTPStatusError("quota", request=response.request, response=response)
    with pytest.raises(ProviderError) as caught:
        await provider.turn([Message("user", "test")], [], choice="none", max_tokens=32)
    assert caught.value.kind == "quota" and inner.turn.await_count == 1


async def test_anthropic_native_tool_round_and_stream():
    requests = []
    tools = [ToolDefinition("status", "设备状态", {"type": "object", "properties": {}})]
    events = [
        {
            "type": "message_start",
            "message": {"usage": {"input_tokens": 3, "cache_read_input_tokens": 2, "output_tokens": 0}},
        },
        {
            "type": "content_block_start",
            "index": 0,
            "content_block": {"type": "tool_use", "id": "call-1", "name": "status", "input": {}},
        },
        {
            "type": "content_block_delta",
            "index": 0,
            "delta": {"type": "input_json_delta", "partial_json": '{"code":'},
        },
        {
            "type": "content_block_delta",
            "index": 0,
            "delta": {"type": "input_json_delta", "partial_json": '"ZH-G-000001"}'},
        },
        {"type": "message_delta", "delta": {"stop_reason": "tool_use"}, "usage": {"output_tokens": 4}},
        {"type": "message_stop"},
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        requests.append(body)
        if body["stream"]:
            return httpx.Response(200, text="".join(f"data: {json.dumps(event)}\n\n" for event in events))
        return httpx.Response(
            200,
            json={
                "content": [{"type": "text", "text": "设备在线"}],
                "stop_reason": "end_turn",
                "usage": {"input_tokens": 9, "output_tokens": 3},
            },
        )

    async with httpx.AsyncClient(
        base_url="https://example.test/v1/", transport=httpx.MockTransport(handler)
    ) as client:
        provider = AnthropicToolProvider(client, "claude-test")
        start = [Message("system", "运维助手"), Message("user", "查询设备")]
        turn = await provider.turn(start, tools, choice="auto", max_tokens=64, stream=True)
        assert turn.calls == (ToolCall("call-1", "status", '{"code": "ZH-G-000001"}'),)
        assert turn.finish_reason == "tool_calls" and turn.usage and turn.usage.cached_tokens == 2
        final = await provider.turn(
            [*start, turn, ToolResultMessage("call-1", "online")], tools, choice="none", max_tokens=64
        )
        assert final.text == "设备在线" and final.finish_reason == "stop"
    assert requests[0]["system"] == "运维助手"
    assert requests[0]["tools"][0]["input_schema"] == tools[0].parameters
    assert requests[1]["messages"][-1]["content"][0]["tool_use_id"] == "call-1"


async def test_provider_switch_never_reuses_other_chat_key(client: httpx.AsyncClient):
    path = "/api/v1/model-settings"
    assert (
        await client.put(path, json={"api_key": "bailian-key", "chat_model": "qwen-plus"})
    ).status_code == 200
    assert (
        await client.put(
            path, json={"provider": "deepseek", "use_saved_key": True, "chat_model": "deepseek-chat"}
        )
    ).status_code == 400
    response = await client.put(
        path, json={"provider": "deepseek", "api_key": "deepseek-key", "chat_model": "deepseek-chat"}
    )
    assert response.status_code == 200 and response.json()["provider"] == "deepseek"
    assert response.json()["embedding_key_configured"] is True
    assert "bailian-key" not in response.text and "deepseek-key" not in response.text
    assert (await client.get(path)).json()["provider"] == "deepseek"
