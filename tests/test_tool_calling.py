import asyncio
import json
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import FastAPI
from openai import AsyncOpenAI
from pydantic import SecretStr

from zhivai.embedding.service import EmbeddingConfig, EmbeddingService
from zhivai.llm.contracts import Message
from zhivai.llm.openai_tools import OpenAIToolProvider
from zhivai.llm.tool_contracts import ToolCall, ToolDefinition, ToolTurn
from zhivai.services.chat import chat_with_tools
from zhivai.services.retrieval.service import RetrievalService
from zhivai.services.retrieval.store import FlatVectorStore
from zhivai.services.tools.device_status import DeviceStatusArgs, device_count_tool
from zhivai.services.tools.knowledge import knowledge_tool
from zhivai.services.tools.registry import ToolRegistry, bind_tool


async def test_loop_parallel_errors_and_fallback() -> None:
    async def slow(args: DeviceStatusArgs) -> dict[str, object]:
        await asyncio.sleep(1)
        return {"device_code": args.device_code}

    tools = ToolRegistry([bind_tool("status", "查询状态", DeviceStatusArgs, slow)], timeout=0.01)
    calls = (
        ToolCall("a", "status", '{"device_code":"301"}'),
        ToolCall("b", "status", '{"device_code":"ZH-A-000001"}'),
        ToolCall("c", "unknown", "{}"),
        ToolCall("d", "status", '{"device_code":"ZH-A-000002"}'),
    )
    provider = AsyncMock()
    provider.turn.side_effect = [
        ToolTurn("", calls, "tool_calls"),
        ToolTurn("资料不足", finish_reason="stop"),
    ]
    result = await chat_with_tools(provider, tools, "设备状态", max_steps=1, max_calls_per_step=3)
    assert result.step_limit_reached and result.answer == "资料不足"
    assert [call.error for call in result.tool_calls] == [
        "invalid_arguments",
        "tool_timeout",
        "unknown_tool",
        "tool_limit",
    ]
    final = provider.turn.await_args_list[1]
    assert final.kwargs["choice"] == "none"
    history = final.args[0]
    assert history[2].calls == calls
    assert [message.call_id for message in history[3:]] == ["a", "b", "c", "d"]
    assert all(not json.loads(message.content)["ok"] for message in history[3:])


async def test_duplicate_call_ids_are_rejected_before_execution() -> None:
    handler = AsyncMock()
    tools = ToolRegistry([bind_tool("status", "查询状态", DeviceStatusArgs, handler)])
    call = ToolCall("same", "status", '{"device_code":"ZH-A-000001"}')
    provider = AsyncMock()
    provider.turn.return_value = ToolTurn("", (call, call), "tool_calls")
    with pytest.raises(ValueError, match="ID"):
        await chat_with_tools(provider, tools, "设备状态")
    handler.assert_not_awaited()


async def test_knowledge_tool_returns_real_retrieval_hits() -> None:
    config = EmbeddingConfig("test", 2)
    embedding = AsyncMock()
    embedding.embed.side_effect = [[[1.0, 0.0], [0.0, 1.0], [-1.0, 0.0]], [[0.0, 1.0]]]
    service = RetrievalService(EmbeddingService(embedding, config), FlatVectorStore(config))
    registry = ToolRegistry([knowledge_tool(service)])
    result, summary = await registry.run(ToolCall("lookup", "search_knowledge", '{"query":"诊断依据"}'))
    assert summary.ok
    hits = json.loads(result.content)["data"]["hits"]
    assert hits[0]["chunk_id"] == "demo-02"
    assert "故障诊断" in hits[0]["text"]
    assert hits[0]["doc_id"] == "demo-guide"


async def test_stream_collects_interleaved_tool_calls() -> None:
    base = {"id": "stream", "object": "chat.completion.chunk", "created": 1, "model": "test"}
    deltas = [
        {
            "tool_calls": [
                {
                    "index": 1,
                    "id": "call-b",
                    "type": "function",
                    "function": {"name": "search_", "arguments": '{"query":'},
                },
                {
                    "index": 0,
                    "id": "call-a",
                    "type": "function",
                    "function": {"name": "get_device_status", "arguments": '{"device_code":'},
                },
            ]
        },
        {
            "tool_calls": [
                {"index": 0, "function": {"arguments": '"ZH-A-000001"}'}},
                {"index": 1, "function": {"name": "knowledge", "arguments": '"水泵"}'}},
            ]
        },
        {"content": "正在查询"},
    ]
    chunks = [
        {
            **base,
            "choices": [{"index": 0, "delta": delta, "finish_reason": "tool_calls" if index == 2 else None}],
        }
        for index, delta in enumerate(deltas)
    ]
    chunks.append({**base, "choices": []})
    body = "".join(f"data: {json.dumps(chunk)}\n\n" for chunk in chunks) + "data: [DONE]\n\n"

    def handler(request: httpx.Request) -> httpx.Response:
        assert json.loads(request.content)["stream"] is True
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, text=body)

    async with AsyncOpenAI(
        api_key="test-key",
        base_url="https://example.test/v1",
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    ) as model:
        received = []
        provider = OpenAIToolProvider(model, "test", on_delta=received.append)
        turn = await provider.turn(
            [Message("user", "查设备")],
            [ToolDefinition("x", "test", {})],
            choice="auto",
            max_tokens=128,
            stream=True,
        )
    assert [(call.id, call.name, json.loads(call.arguments)) for call in turn.calls] == [
        ("call-a", "get_device_status", {"device_code": "ZH-A-000001"}),
        ("call-b", "search_knowledge", {"query": "水泵"}),
    ]
    assert received == ["正在查询"] and turn.text == "正在查询"


async def test_chat_api_real_device_query_and_tool_feedback(
    app: FastAPI, client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    created = await client.post(
        "/api/v1/devices",
        json={
            "code": "ZH-A-000001",
            "name": "一号水泵",
            "workshop": "动力车间",
            "status": "online",
        },
    )
    assert created.status_code == 201
    configured = await client.put(
        "/api/v1/model-settings", json={"api_key": "test-key", "chat_model": "qwen-plus"}
    )
    assert configured.status_code == 200
    from zhivai.core.model_settings import ModelConfigurations

    original_get = ModelConfigurations.get

    async def get_without_embedding(self):
        settings = await original_get(self)
        return settings.model_copy(update={"embedding_model": None})

    monkeypatch.setattr(ModelConfigurations, "get", get_without_embedding)
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        seen.append(payload)
        assert payload["tool_choice"] == "auto"
        if len(seen) == 1:
            assert {tool["function"]["name"] for tool in payload["tools"]} == {
                "get_device_status",
                "search_knowledge",
                "get_device_telemetry",
                "find_devices",
                "count_devices_by_status",
                "control_device",
            }
            message = {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": "a",
                        "type": "function",
                        "function": {
                            "name": "get_device_status",
                            "arguments": '{"device_code":"ZH-A-000001"}',
                        },
                    },
                    {
                        "id": "b",
                        "type": "function",
                        "function": {"name": "search_knowledge", "arguments": '{"query":"水泵"}'},
                    },
                ],
            }
            reason = "tool_calls"
        else:
            assert payload["messages"][2]["tool_calls"][0]["id"] == "a"
            results = payload["messages"][3:]
            assert [item["tool_call_id"] for item in results] == ["a", "b"]
            assert json.loads(results[0]["content"])["data"]["status"] == "online"
            assert json.loads(results[1]["content"])["error"] == "DEPENDENCY_UNAVAILABLE"
            message = {"role": "assistant", "content": "台账显示一号水泵在线。"}
            reason = "stop"
        return httpx.Response(
            200,
            json={
                "id": "test",
                "object": "chat.completion",
                "created": 1,
                "model": "test",
                "choices": [{"index": 0, "message": message, "finish_reason": reason}],
            },
        )

    def make_client(**kwargs: object) -> AsyncOpenAI:
        return AsyncOpenAI(
            api_key="test-key",
            base_url="https://example.test/v1",
            http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
        )

    monkeypatch.setattr("zhivai.api.v1.endpoints.chat.AsyncOpenAI", make_client)
    response = await client.post("/api/v1/chat", json={"message": "ZH-A-000001 在线吗？"})
    assert response.status_code == 200
    payload = response.json()
    assert payload["answer"] == "台账显示一号水泵在线。"
    assert [call["ok"] for call in payload["tool_calls"]] == [True, False]
    assert payload["tool_calls"][0]["device_code"] == "ZH-A-000001"
    assert payload["step_limit_reached"] is False
    assert len(seen) == 2


async def test_chat_auth_and_model_not_configured(app: FastAPI, client: httpx.AsyncClient) -> None:
    app.state.settings = app.state.settings.model_copy(
        update={
            "device_read_token": SecretStr("read-token"),
            "llm_model": None,
        }
    )
    assert (await client.post("/api/v1/chat", json={"message": "查设备"})).status_code == 401
    assert (
        await client.post(
            "/api/v1/chat", json={"message": "查设备"}, headers={"Authorization": "Bearer read-token"}
        )
    ).status_code == 503


async def test_device_count_is_not_limited_to_the_search_page(
    app: FastAPI, client: httpx.AsyncClient
) -> None:
    for number in range(12):
        response = await client.post(
            "/api/v1/devices",
            json={
                "code": f"ZH-C-{number:06d}",
                "name": "水泵",
                "workshop": "泵站",
                "status": "online",
            },
        )
        assert response.status_code == 201
    assert (await client.delete(f"/api/v1/devices/{response.json()['id']}")).status_code == 204
    registry = ToolRegistry([device_count_tool(app.state.session_factory)])
    result, summary = await registry.run(ToolCall("count", "count_devices_by_status", '{"workshop":"泵站"}'))
    assert summary.ok
    counts = json.loads(result.content)["data"]
    assert counts["total"] == 11 and counts["counts"] == {"online": 11, "offline": 0, "unknown": 0}
    assert counts["by_source"]["manual"] == counts["counts"]
    assert counts["gateway_connected"] is None
