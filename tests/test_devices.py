import asyncio
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from httpx import AsyncClient
from pydantic import SecretStr
from sqlalchemy import event, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import selectinload

from zhivai.api.deps import get_device_service
from zhivai.db.models import Base, Device, Tag
from zhivai.repositories.device import DeviceRepository
from zhivai.services.device_cache import DeviceCache

VALID = {"code": "ZH-A-000001", "name": "循环泵", "workshop": "泵站 A", "status": "online"}
DEVICES = "/api/v1/devices"


async def test_create_get_patch_delete(client: AsyncClient) -> None:
    created = await client.post(DEVICES, json=VALID)
    assert created.status_code == 201
    location = created.headers["location"]
    assert location == f"{DEVICES}/{created.json()['id']}"
    assert created.json()["display_name"] == "ZH-A-000001 · 循环泵"
    assert (await client.get(location)).headers["etag"] == created.headers["etag"]
    assert (await client.get(location, headers={"If-None-Match": created.headers["etag"]})).status_code == 304
    patched = await client.patch(location, json={"status": "offline"})
    assert patched.status_code == 200
    assert patched.json()["name"] == "循环泵"
    assert patched.json()["status"] == "offline"
    deleted = await client.delete(location)
    assert deleted.status_code == 204 and not deleted.content
    missing = await client.get(location)
    assert missing.status_code == 404 and missing.json()["code"] == "DEVICE_NOT_FOUND"
    assert (await client.get(DEVICES)).json()["items"] == []


async def test_duplicate_conflict_does_not_break_next_write(client: AsyncClient) -> None:
    assert (await client.post(DEVICES, json=VALID)).status_code == 201
    duplicate = await client.post(DEVICES, json=VALID)
    assert duplicate.status_code == 409
    assert duplicate.json()["code"] == "DEVICE_CODE_DUPLICATED"
    assert (await client.post(DEVICES, json={**VALID, "code": "ZH-A-000002"})).status_code == 201


async def test_insert_rolls_back_on_service_failure(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    add = DeviceRepository.add

    async def fail_after_flush(self: DeviceRepository, device: Device) -> None:
        await add(self, device)
        raise RuntimeError("stopped after flush")

    with monkeypatch.context() as patcher:
        patcher.setattr(DeviceRepository, "add", fail_after_flush)
        assert (await client.post(DEVICES, json=VALID)).status_code == 500
    assert (await client.post(DEVICES, json=VALID)).status_code == 201


async def test_eager_tag_loading_is_two_queries(client: AsyncClient, app: FastAPI) -> None:
    factory: async_sessionmaker[AsyncSession] = app.state.session_factory
    async with factory() as session, session.begin():
        tag = Tag(name="泵")
        for i in (1, 2):
            session.add(Device(code=f"ZH-A-{i:06d}", name=f"泵 {i}", workshop="A", tags=[tag]))

    statements: list[str] = []

    @event.listens_for(app.state.engine.sync_engine, "before_cursor_execute")
    def capture(_conn: object, _cursor: object, sql: str, *_rest: object) -> None:
        statements.append(sql)

    async with factory() as session:
        devices = (await session.scalars(select(Device).options(selectinload(Device.tags)))).all()
        assert [[tag.name for tag in device.tags] for device in devices] == [["泵"], ["泵"]]
    assert len(statements) == 2


async def test_cursor_search_and_query_count(client: AsyncClient, app: FastAPI) -> None:
    for i in range(1, 5):
        data = {**VALID, "code": f"ZH-A-{i:06d}", "name": f"泵{i}%"}
        assert (await client.post(DEVICES, json=data)).status_code == 201

    queries: list[str] = []

    @event.listens_for(app.state.engine.sync_engine, "before_cursor_execute")
    def capture(_conn: object, _cursor: object, sql: str, *_rest: object) -> None:
        queries.append(sql)

    first = (await client.get(DEVICES, params={"limit": 2, "q": "%", "workshop": "泵站 A"})).json()
    assert first["has_more"] is True and len(first["items"]) == 2
    assert first["total"] == 4
    second = (await client.get(DEVICES, params={"limit": 2, "cursor": first["next_cursor"]})).json()
    assert second["has_more"] is False
    assert second["total"] == 4
    assert {row["id"] for row in first["items"]}.isdisjoint(row["id"] for row in second["items"])
    assert len(queries) == 4
    assert (await client.get(DEVICES, params={"q": "_"})).json()["items"] == []


@pytest.mark.parametrize("changes", [{"code": "bad"}, {"name": " "}, {"workshop": " "}, {"status": "ONLINE"}])
async def test_invalid_body_uses_safe_envelope(client: AsyncClient, changes: dict[str, str]) -> None:
    response = await client.post(DEVICES, json={**VALID, **changes}, headers={"X-Request-ID": "trace-check"})
    assert response.status_code == 422
    assert response.json()["code"] == "VALIDATION_ERROR"
    assert response.json()["request_id"] == response.headers["x-request-id"] == "trace-check"
    assert "x-process-time-ms" in response.headers
    assert "input" not in response.json()["detail"][0]


async def test_limit_and_explicit_null_validation(client: AsyncClient) -> None:
    assert (await client.get(DEVICES, params={"limit": 101})).status_code == 422
    assert (await client.patch(f"{DEVICES}/1", json={"name": None})).status_code == 422


async def test_internal_error_is_redacted(client: AsyncClient, app: FastAPI) -> None:
    def broken_service() -> None:
        raise RuntimeError("sensitive-database-details")

    app.dependency_overrides[get_device_service] = broken_service
    response = await client.get(DEVICES, headers={"X-Request-ID": "trace-500"})
    assert response.status_code == 500
    assert response.json() == {
        "code": "INTERNAL_ERROR",
        "message": "服务内部错误",
        "request_id": "trace-500",
        "detail": None,
    }
    assert "sensitive-database-details" not in response.text


async def test_read_token_cannot_write(client: AsyncClient, app: FastAPI) -> None:
    app.state.settings.device_read_token = SecretStr("read-example")
    app.state.settings.device_write_token = SecretStr("write-example")
    assert (await client.post(DEVICES, json=VALID)).status_code == 401
    assert (await client.get(DEVICES, headers={"Authorization": "Bearer read-example"})).status_code == 200
    forbidden = await client.post(DEVICES, json=VALID, headers={"Authorization": "Bearer read-example"})
    assert forbidden.status_code == 403
    assert (
        await client.post(DEVICES, json=VALID, headers={"Authorization": "Bearer write-example"})
    ).status_code == 201


async def test_cache_hit_invalidation_and_write_limit(client: AsyncClient, app: FastAPI) -> None:
    redis = AsyncMock()
    app.state.redis = redis
    app.state.device_cache = DeviceCache(redis, ttl=30)
    redis.eval.return_value = 1
    redis.get.return_value = None
    created = await client.post(DEVICES, json=VALID)
    assert created.status_code == 201
    location = created.headers["location"]
    device_id = created.json()["id"]
    await client.get(location)
    key, cache_value = redis.set.await_args.args
    assert key == f"zhivai:device:v1:{device_id}"
    assert redis.set.await_args.kwargs == {"ex": 30}
    redis.get.return_value = cache_value
    assert (await client.get(location)).json()["status"] == "online"
    redis.set.assert_awaited_once()

    assert (await client.patch(location, json={"status": "offline"})).status_code == 200
    redis.delete.assert_awaited_once_with(key)
    redis.eval.return_value = 0
    rejected = await client.delete(location)
    assert rejected.status_code == 429 and rejected.headers["retry-after"] == "60"


async def test_sse_replays_only_remaining_events(client: AsyncClient) -> None:
    device = await client.post(DEVICES, json=VALID)
    path = device.headers["location"] + "/events"
    full = await client.get(path)
    assert full.headers["content-type"].startswith("text/event-stream")
    assert "event: snapshot" in full.text and "event: done" in full.text
    replay = await client.get(path, headers={"Last-Event-ID": "1"})
    assert "event: snapshot" not in replay.text and "event: done" in replay.text
    assert (await client.get(path, headers={"Last-Event-ID": "2"})).status_code == 204


def test_websocket_snapshot_and_cancel(app: FastAPI) -> None:
    with TestClient(app) as client:

        async def setup() -> None:
            async with app.state.engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)

        assert client.portal is not None
        client.portal.call(setup)
        device = client.post(DEVICES, json=VALID)
        path = device.headers["location"] + "/events/ws"
        with client.websocket_connect(path) as socket:
            socket.send_json({"type": "cancel"})
            assert socket.receive_json() == {"type": "cancelled"}
        with client.websocket_connect(path) as socket:
            socket.send_json({"type": "start"})
            assert socket.receive_json()["device"]["code"] == VALID["code"]


async def test_log_worker_drains_queue_and_propagates_failure(tmp_path: Path) -> None:
    from zhivai.services.log_worker import count_files

    file = tmp_path / "events.jsonl"
    file.write_text('{"level":"warning","device_id":"edge-1"}\n', encoding="utf-8")
    assert await count_files([file] * 10, workers=2, queue_size=1) == {"warning": 10}
    with pytest.raises(ExceptionGroup) as raised:
        await asyncio.wait_for(
            count_files([tmp_path / "missing", *([file] * 10)], workers=2, queue_size=1), 2
        )
    assert raised.value.subgroup(FileNotFoundError) is not None
