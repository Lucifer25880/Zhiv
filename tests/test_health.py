"""健康检查接口。"""

from httpx import AsyncClient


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
    assert names == {"mysql", "redis"}


async def test_openapi_is_served(client: AsyncClient) -> None:
    """Swagger 能打开的前提是 openapi.json 可生成。"""
    resp = await client.get("/openapi.json")
    assert resp.status_code == 200
    paths = resp.json()["paths"]
    assert "/api/v1/health/live" in paths
