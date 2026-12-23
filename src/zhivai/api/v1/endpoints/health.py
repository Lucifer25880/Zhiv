"""健康检查。

区分两个探针，是容器编排的硬要求：

- ``/health/live``  存活探针：进程还在转就返回 200。**不检查依赖**，
  否则数据库抖一下 k8s 就会重启你的进程，把小故障放大成雪崩。
- ``/health/ready`` 就绪探针：依赖可用才返回 200。依赖没好时把流量摘掉，
  但不要重启。

就绪探针并行检查数据库和缓存，每个探测有独立超时。
"""

from asyncio import TaskGroup, timeout
from collections.abc import Awaitable
from datetime import UTC, datetime
from typing import Annotated, Literal, cast

from fastapi import APIRouter, Depends, Request, Response, status
from pydantic import BaseModel
from redis.asyncio import Redis
from redis.exceptions import RedisError
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine

from zhivai import __version__
from zhivai.core.settings import Settings, get_settings
from zhivai.core.timing import async_timed

router = APIRouter(prefix="/health", tags=["health"])

SettingsDep = Annotated[Settings, Depends(get_settings)]


class LiveResponse(BaseModel):
    status: Literal["ok"] = "ok"
    app: str
    version: str
    env: str
    time: datetime


class DependencyStatus(BaseModel):
    name: str
    status: Literal["ok", "unavailable", "not_configured"]
    detail: str | None = None


class ReadyResponse(BaseModel):
    status: Literal["ok", "degraded"]
    checks: list[DependencyStatus]
    auth_required: bool = False


@router.get("/live", summary="存活探针")
@async_timed
async def live(settings: SettingsDep) -> LiveResponse:
    return LiveResponse(
        app=settings.app_name,
        version=__version__,
        env=settings.env,
        time=datetime.now(UTC),
    )


@router.get(
    "/ready",
    summary="就绪探针",
    status_code=status.HTTP_200_OK,
    responses={503: {"description": "依赖未就绪"}},
)
async def ready(request: Request, response: Response) -> ReadyResponse:
    async with TaskGroup() as tasks:
        database = tasks.create_task(_database_status(cast(AsyncEngine, request.app.state.engine)))
        cache = tasks.create_task(_redis_status(cast(Redis | None, request.app.state.redis)))
    checks = [database.result(), cache.result()]
    settings: Settings = request.app.state.settings
    auth_required = bool(settings.device_read_token or settings.device_write_token or settings.is_prod)
    if any(check.status == "unavailable" for check in checks):
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        return ReadyResponse(status="degraded", checks=checks, auth_required=auth_required)
    return ReadyResponse(status="ok", checks=checks, auth_required=auth_required)


async def _database_status(engine: AsyncEngine) -> DependencyStatus:
    name = engine.url.get_backend_name()
    try:
        async with timeout(2), engine.connect() as connection:
            await connection.execute(text("SELECT 1"))
    except (SQLAlchemyError, OSError, TimeoutError):
        return DependencyStatus(name=name, status="unavailable")
    return DependencyStatus(name=name, status="ok")


async def _redis_status(redis: Redis | None) -> DependencyStatus:
    if redis is None:
        return DependencyStatus(name="redis", status="not_configured")
    try:
        async with timeout(2):
            if await cast(Awaitable[bool], redis.ping()):
                return DependencyStatus(name="redis", status="ok")
    except (RedisError, TimeoutError):
        pass
    return DependencyStatus(name="redis", status="unavailable")
