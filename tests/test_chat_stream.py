import asyncio
import json

import httpx
import pytest
from fastapi import FastAPI
from starlette.requests import ClientDisconnect
from starlette.types import Message, Scope

from zhivai.services.chat import ChatEventSink, ChatResult

CONVERSATION = "a" * 32
TURN = "b" * 32
PAYLOAD = {"message": "查设备", "conversation_id": CONVERSATION, "turn_id": TURN}


async def test_stream_events_and_saved_history(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def answer(*args: object, on_event: ChatEventSink) -> ChatResult:
        on_event("delta", {"text": "查询中"})
        on_event("reset", {})
        on_event("tool_start", {"tools": ["count_devices_by_status"]})
        on_event("delta", {"text": "设备"})
        on_event("delta", {"text": "正在运行"})
        return ChatResult(answer="设备正在运行", tool_calls=[], step_limit_reached=False)

    monkeypatch.setattr("zhivai.api.v1.endpoints.chat._answer", answer)
    await client.put(f"/api/v1/chat/conversations/{CONVERSATION}")
    response = await client.post("/api/v1/chat/stream", json=PAYLOAD)
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    assert response.headers["x-accel-buffering"] == "no"
    assert [line for line in response.text.splitlines() if line.startswith("event:")] == [
        "event: meta",
        "event: delta",
        "event: reset",
        "event: tool_start",
        "event: delta",
        "event: delta",
        "event: done",
    ]
    history = (await client.get("/api/v1/chat/conversations")).json()
    assert history[0]["turns"][0]["result"]["answer"] == "设备正在运行"
    assert history[0]["turns"][0]["status"] == "completed"
    replay = await client.post("/api/v1/chat/stream", json=PAYLOAD)
    assert replay.text.startswith("event: done")


async def test_stream_error_preserves_partial_text(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def answer(*args: object, on_event: ChatEventSink) -> ChatResult:
        on_event("delta", {"text": "部分回答"})
        raise ValueError("upstream failed")

    monkeypatch.setattr("zhivai.api.v1.endpoints.chat._answer", answer)
    await client.put(f"/api/v1/chat/conversations/{CONVERSATION}")
    response = await client.post("/api/v1/chat/stream", json=PAYLOAD)
    assert "event: error" in response.text and "event: done" not in response.text
    turn = (await client.get("/api/v1/chat/conversations")).json()[0]["turns"][0]
    assert turn["status"] == "failed" and turn["result"]["answer"] == "部分回答"
    assert (await client.post("/api/v1/chat/stream", json=PAYLOAD)).status_code == 409


@pytest.mark.parametrize("spec_version", ["2.3", "2.4"])
async def test_disconnect_cancels_upstream_and_stores_partial(
    app: FastAPI, client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, spec_version: str
) -> None:
    disconnected = asyncio.Event()
    upstream_closed = asyncio.Event()

    async def answer(*args: object, on_event: ChatEventSink) -> ChatResult:
        try:
            on_event("delta", {"text": "已生成"})
            await asyncio.Event().wait()
            raise AssertionError("upstream was not cancelled")
        finally:
            upstream_closed.set()

    monkeypatch.setattr("zhivai.api.v1.endpoints.chat._answer", answer)
    await client.put(f"/api/v1/chat/conversations/{CONVERSATION}")
    request_sent = False

    async def receive() -> Message:
        nonlocal request_sent
        if not request_sent:
            request_sent = True
            return {"type": "http.request", "body": json.dumps(PAYLOAD).encode(), "more_body": False}
        await disconnected.wait()
        return {"type": "http.disconnect"}

    async def send(message: Message) -> None:
        if message["type"] == "http.response.body" and b"event: delta" in message.get("body", b""):
            disconnected.set()
            if spec_version == "2.4":
                raise OSError("client disconnected")

    scope: Scope = {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": spec_version},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": "/api/v1/chat/stream",
        "raw_path": b"/api/v1/chat/stream",
        "query_string": b"",
        "root_path": "",
        "headers": [(b"content-type", b"application/json")],
        "client": ("127.0.0.1", 1234),
        "server": ("test", 80),
    }
    try:
        await asyncio.wait_for(app(scope, receive, send), timeout=4)
    except ClientDisconnect:
        if spec_version != "2.4":
            raise
    assert upstream_closed.is_set()
    turn = (await client.get("/api/v1/chat/conversations")).json()[0]["turns"][0]
    assert turn["status"] == "cancelled" and turn["result"]["answer"] == "已生成"
