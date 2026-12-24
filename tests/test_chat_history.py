import asyncio
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import FastAPI
from pydantic import SecretStr
from sqlalchemy import func, select

from zhivai.db.models import ChatTurnRecord
from zhivai.services.chat import ChatResult
from zhivai.services.tools.registry import ToolExecution

CONVERSATION = "a" * 32
TURN = "b" * 32


async def test_history_persists_pending_and_completed_turns(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    started = asyncio.Event()
    release = asyncio.Event()
    result = ChatResult(
        answer="设备在线",
        tool_calls=[
            ToolExecution(
                call_id="call",
                tool_name="get_device_status",
                ok=True,
                elapsed_ms=8,
                device_code="ZH-A-000001",
            )
        ],
        step_limit_reached=False,
    )

    async def answer(*args: object) -> ChatResult:
        started.set()
        await release.wait()
        return result

    monkeypatch.setattr("zhivai.api.v1.endpoints.chat._answer", answer)
    assert (await client.put(f"/api/v1/chat/conversations/{CONVERSATION}")).status_code == 204
    payload = {"message": "查设备", "conversation_id": CONVERSATION, "turn_id": TURN}
    task = asyncio.create_task(client.post("/api/v1/chat", json=payload))
    try:
        await asyncio.wait_for(started.wait(), timeout=3)
        pending = (await client.get("/api/v1/chat/conversations")).json()
        assert pending[0]["turns"][0]["status"] == "pending"
        assert (await client.post("/api/v1/chat", json=payload)).status_code == 409
        assert (await client.delete(f"/api/v1/chat/conversations/{CONVERSATION}")).status_code == 409
    finally:
        release.set()
    assert (await task).status_code == 200
    history = (await client.get("/api/v1/chat/conversations")).json()
    assert history[0]["title"] == "查设备"
    assert history[0]["turns"][0]["status"] == "completed"
    assert history[0]["turns"][0]["result"]["tool_calls"][0]["device_code"] == "ZH-A-000001"
    repeated = await client.post("/api/v1/chat", json=payload)
    assert repeated.json() == result.model_dump()


async def test_history_owner_and_import_idempotency(
    app: FastAPI, client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    app.state.settings = app.state.settings.model_copy(
        update={
            "device_read_token": SecretStr("reader"),
            "device_write_token": SecretStr("writer"),
        }
    )
    reader = {"Authorization": "Bearer reader"}
    writer = {"Authorization": "Bearer writer"}
    result = ChatResult(answer="历史答案", tool_calls=[], step_limit_reached=False)
    data = {
        "conversations": [
            {
                "id": CONVERSATION,
                "title": "历史会话",
                "updated_at": "2026-12-23T00:00:00Z",
                "turns": [
                    {"question": "第一问", "result": result.model_dump()},
                    {"question": "第二问", "error": "已中断"},
                ],
            }
        ]
    }
    for _ in range(2):
        assert (
            await client.post("/api/v1/chat/conversations/import", json=data, headers=reader)
        ).status_code == 204
    own = (await client.get("/api/v1/chat/conversations", headers=reader)).json()
    assert [turn["question"] for turn in own[0]["turns"]] == ["第一问", "第二问"]
    assert own[0]["turns"][0]["source"] == "browser_import"
    assert (await client.get("/api/v1/chat/conversations", headers=writer)).json() == []
    model = AsyncMock()
    monkeypatch.setattr("zhivai.api.v1.endpoints.chat._answer", model)
    denied = await client.post(
        "/api/v1/chat",
        headers=writer,
        json={"message": "查", "conversation_id": CONVERSATION, "turn_id": TURN},
    )
    assert denied.status_code == 404
    model.assert_not_awaited()
    assert (await client.get("/api/v1/health/ready")).json()["auth_required"] is True


async def test_delete_conversation_checks_owner_and_removes_turns(
    app: FastAPI, client: httpx.AsyncClient
) -> None:
    app.state.settings = app.state.settings.model_copy(
        update={"device_read_token": SecretStr("reader"), "device_write_token": SecretStr("writer")}
    )
    reader = {"Authorization": "Bearer reader"}
    writer = {"Authorization": "Bearer writer"}
    path = f"/api/v1/chat/conversations/{CONVERSATION}"
    imported = {
        "conversations": [
            {
                "id": CONVERSATION,
                "title": "旧会话",
                "updated_at": "2026-12-23T00:00:00Z",
                "turns": [{"question": "设备状态？", "error": "已中断"}],
            }
        ]
    }
    assert (
        await client.post("/api/v1/chat/conversations/import", json=imported, headers=reader)
    ).status_code == 204
    assert (await client.delete(path, headers=writer)).status_code == 404
    assert (await client.delete(path, headers=reader)).status_code == 204
    assert (await client.get("/api/v1/chat/conversations", headers=reader)).json() == []
    async with app.state.session_factory() as db:
        assert await db.scalar(select(func.count()).select_from(ChatTurnRecord)) == 0
