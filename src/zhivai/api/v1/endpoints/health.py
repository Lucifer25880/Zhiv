"""健康检查。

区分两个探针，是容器编排的硬要求：

- ``/health/live``  存活探针：进程还在转就返回 200。**不检查依赖**，
  否则数据库抖一下 k8s 就会重启你的进程，把小故障放大成雪崩。
- ``/health/ready`` 就绪探针：依赖可用才返回 200。依赖没好时把流量摘掉，
  但不要重启。

第一阶段还没有 MySQL / Redis，ready 先把检查项留成占位，
p1-19 接 Docker Compose 时再逐个补真实探测。
"""

from datetime import UTC, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, status
from pydantic import BaseModel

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
async def ready() -> ReadyResponse:
    checks = [
        DependencyStatus(name="mysql", status="not_configured", detail="阶段 1 尚未接入"),
        DependencyStatus(name="redis", status="not_configured", detail="阶段 1 尚未接入"),
    ]
    return ReadyResponse(status="ok", checks=checks)
