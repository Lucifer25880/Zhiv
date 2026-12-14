"""健康检查接口。"""

from unittest.mock import AsyncMock

from fastapi import FastAPI
from httpx import AsyncClient
from redis.exceptions import ConnectionError


async def test_live_returns_ok(client: AsyncClient) -> None:
    resp = await client.get("/api/v1/health/live")
    assert resp.status_code == 200

    body = resp.json()
    assert body["status"] == "ok"
    assert body["app"] == "zhivai"
    assert body["env"] == "test"
    assert body["version"]


async def test_ready_reports_dependencies(client: AsyncClient) -> None:
    resp = await client.get("/api/v1/health/ready")
    assert resp.status_code == 200

    body = resp.json()
    assert body["status"] == "ok"
    names = {c["name"] for c in body["checks"]}
    assert names == {"sqlite", "redis"}


async def test_openapi_is_served(client: AsyncClient) -> None:
    """Swagger 能打开的前提是 openapi.json 可生成。"""
    resp = await client.get("/openapi.json")
    assert resp.status_code == 200
    paths = resp.json()["paths"]
    assert "/api/v1/health/live" in paths


async def test_redis_outage_keeps_live_but_fails_readiness(app: FastAPI, client: AsyncClient) -> None:
    cache = AsyncMock()
    cache.ping.side_effect = ConnectionError("private connection details")
    app.state.redis = cache
    ready = await client.get("/api/v1/health/ready")
    assert ready.status_code == 503
    assert ready.json()["status"] == "degraded"
    assert "private connection details" not in ready.text
    assert (await client.get("/api/v1/health/live")).status_code == 200
