import json
from decimal import Decimal
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import FastAPI
from openai import AsyncOpenAI

from zhivai.llm.contracts import Capability, Message, Usage
from zhivai.llm.gateway import RetryingToolProvider
from zhivai.llm.routing import (
    RoutedProvider,
    RoutingConfig,
    TokenPrice,
    cache_static,
    cached_static,
    select_route,
)
from zhivai.llm.tool_contracts import ToolCall, ToolDefinition, ToolResultMessage, ToolTurn
from zhivai.llm.usage import BudgetExceeded, UsageMeter, daily_summary


def test_conservative_routing_and_price():
    config = RoutingConfig(enabled=True, fast_model="fast", fast_supports_tools=True)
    assert select_route("你好", config) == "fast_static"
    assert select_route("当前一共有多少台设备？", config) == "fast_count"
    assert select_route("启动设备", config) == "primary"
    assert (
        select_route("当前一共有多少台设备？", config.model_copy(update={"fast_supports_tools": False}))
        == "primary"
    )
    price = TokenPrice(input_usd=Decimal("2"), output_usd=Decimal("8"), cached_input_usd=Decimal("0.5"))
    assert price.cost(Usage(1000, 200, 600)) == Decimal("0.0027")
    cache_static(("profile-a", "model", "你好"), "你好！")
    assert cached_static(("profile-a", "model", "你好")) == "你好！"
    assert cached_static(("profile-b", "model", "你好")) is None


async def test_fast_quality_gate_and_tool_restriction():
    fast_inner, strong_inner = AsyncMock(), AsyncMock()
    fast = RetryingToolProvider(fast_inner, "bailian", "fast", Capability())
    primary = RetryingToolProvider(strong_inner, "bailian", "strong", Capability())
    messages = [Message("user", "一共有多少台设备")]
    tools = [
        ToolDefinition("count_devices_by_status", "count", {}),
        ToolDefinition("control_device", "control", {}),
    ]
    fast_inner.turn.return_value = ToolTurn("猜测有10台", finish_reason="stop")
    strong_inner.turn.return_value = ToolTurn(
        "", (ToolCall("count", "count_devices_by_status", "{}"),), "tool_calls"
    )
    routed = RoutedProvider(primary, fast, "fast_count", on_delta=lambda _: None)
    result = await routed.turn(messages, tools, choice="auto", max_tokens=1024, stream=True)
    assert result.calls[0].name == "count_devices_by_status" and routed.route == "fallback_primary"
    assert [tool.name for tool in fast_inner.turn.await_args.args[1]] == ["count_devices_by_status"]
    assert not fast_inner.turn.await_args.kwargs["stream"]


@pytest.mark.parametrize("answer", ["共有 33 台", "共有 55 台"])
async def test_fast_count_final_checks_tool_evidence(answer: str):
    fast_inner, primary_inner = AsyncMock(), AsyncMock()
    call = ToolCall("c", "count_devices_by_status", "{}")
    tool_turn = ToolTurn("", (call,), "tool_calls")
    fast_inner.turn.side_effect = [tool_turn, ToolTurn(answer, finish_reason="stop")]
    primary_inner.turn.return_value = ToolTurn("共有 33 台", finish_reason="stop")
    fast = RetryingToolProvider(fast_inner, "bailian", "fast", Capability())
    primary = RetryingToolProvider(primary_inner, "bailian", "primary", Capability())
    routed = RoutedProvider(primary, fast, "fast_count", on_delta=lambda _: None)
    tools = [ToolDefinition("count_devices_by_status", "count", {})]
    question = Message("user", "共有多少台设备")
    assert (await routed.turn([question], tools, choice="auto", max_tokens=1024)).calls == (call,)
    final = await routed.turn(
        [question, tool_turn, ToolResultMessage("c", '{"data":{"total":33}}')],
        tools,
        choice="auto",
        max_tokens=1024,
    )
    assert final.text == "共有 33 台"
    assert primary_inner.turn.await_count == (1 if "55" in answer else 0)


async def test_meter_reservation_reconciliation_and_budget(app: FastAPI, client: httpx.AsyncClient):
    config = RoutingConfig(daily_token_limit=1000, primary_price=TokenPrice(input_usd=1, output_usd=2))
    meter = UsageMeter(app.state.session_factory, "a" * 64, "request", config, 0, ("bailian", "model"))
    amount = await meter.reserve("model", [Message("user", "hello")], [], 500)
    await meter.finish(
        provider="bailian",
        model="model",
        reason="primary",
        attempt=0,
        outcome="completed",
        reserved=amount,
        usage=Usage(100, 20, 30),
        elapsed_ms=123,
        ttft_ms=40,
    )
    stats = await daily_summary(app.state.session_factory, "a" * 64)
    assert stats["budget_tokens"] == 120 and stats["calls"] == 1
    assert Decimal(str(stats["cost_usd"])) == Decimal("0.00014")
    assert stats["p95_ms"] == 123 and stats["p95_ttft_ms"] == 40
    with pytest.raises(BudgetExceeded):
        await meter.reserve("model", [Message("user", "hello")], [], 1000)
    assert (await daily_summary(app.state.session_factory, "a" * 64))["budget_tokens"] == 120
    assert (await daily_summary(app.state.session_factory, "b" * 64))["calls"] == 0


async def test_routing_config_requires_separate_provider_key(client: httpx.AsyncClient):
    assert (
        await client.put("/api/v1/model-settings", json={"api_key": "test-key", "chat_model": "main-model"})
    ).status_code == 200
    path = "/api/v1/model-settings/routing"
    payload = {"enabled": True, "fast_provider": "deepseek", "fast_model": "fast-model"}
    assert (await client.put(path, json=payload)).status_code == 400
    saved = await client.put(path, json={**payload, "fast_api_key": "other-key", "daily_token_limit": 10000})
    assert saved.status_code == 200 and saved.json()["fast_key_configured"] is True
    assert "other-key" not in saved.text
    assert (await client.get(path)).json()["fast_model"] == "fast-model"
    assert (await client.get("/api/v1/model-settings/usage")).json()["calls"] == 0


async def test_chat_fast_route_cache_and_real_usage(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
):
    assert (
        await client.put("/api/v1/model-settings", json={"api_key": "test-key", "chat_model": "main-model"})
    ).status_code == 200
    config = {
        "enabled": True,
        "fast_model": "fast-model",
        "fast_price": {"input_usd": 1, "output_usd": 2},
        "fast_supports_tools": True,
    }
    assert (await client.put("/api/v1/model-settings/routing", json=config)).status_code == 200
    requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        requests.append(payload)
        assert payload["model"] == "fast-model"
        return httpx.Response(
            200,
            json={
                "id": "test",
                "object": "chat.completion",
                "created": 1,
                "model": "fast-model",
                "choices": [
                    {
                        "index": 0,
                        "finish_reason": "stop",
                        "message": {"role": "assistant", "content": "您好！"},
                    }
                ],
                "usage": {"prompt_tokens": 50, "completion_tokens": 10, "total_tokens": 60},
            },
        )

    def factory(**kwargs):
        return AsyncOpenAI(**kwargs, http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))

    monkeypatch.setattr("zhivai.api.v1.endpoints.chat.AsyncOpenAI", factory)
    first = await client.post("/api/v1/chat", json={"message": "你好"})
    assert first.status_code == 200
    metrics = first.json()["metrics"]
    assert (
        metrics["route"] == "fast_static" and metrics["input_tokens"] == 50 and metrics["output_tokens"] == 10
    )
    assert Decimal(metrics["cost_usd"]) == Decimal("0.00007")
    second = await client.post("/api/v1/chat", json={"message": "你好"})
    assert second.json()["metrics"]["cache_hit"] is True and len(requests) == 1
    assert (await client.get("/api/v1/model-settings/usage")).json()["calls"] == 1
