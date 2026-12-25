"""请求使用的会话和权限依赖。"""

from collections.abc import AsyncIterator
from hmac import compare_digest
from typing import Annotated, cast

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from redis.asyncio import Redis
from redis.exceptions import RedisError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from zhivai.core.exceptions import (
    AuthenticationRequired,
    PermissionDenied,
    RateLimitExceeded,
    ServiceUnavailable,
)
from zhivai.core.settings import Settings
from zhivai.services.device_cache import DeviceCache
from zhivai.services.device_service import DeviceService
from zhivai.services.rate_limit import allow_device_write

bearer = HTTPBearer(auto_error=False)


async def get_session(request: Request) -> AsyncIterator[AsyncSession]:
    factory = cast(async_sessionmaker[AsyncSession], request.app.state.session_factory)
    async with factory() as session:
        yield session


def get_device_service(
    request: Request, session: Annotated[AsyncSession, Depends(get_session)]
) -> DeviceService:
    return DeviceService(
        session, cast(DeviceCache, request.app.state.device_cache), request.app.state.gateway
    )


def authorize(settings: Settings, supplied: str | None, *, write: bool) -> None:
    if settings.device_write_token is None and settings.device_read_token is None and not settings.is_prod:
        return
    if supplied is not None:
        token = supplied.encode()
        if settings.device_write_token and compare_digest(
            token, settings.device_write_token.get_secret_value().encode()
        ):
            return
        if settings.device_read_token and compare_digest(
            token, settings.device_read_token.get_secret_value().encode()
        ):
            if write:
                raise PermissionDenied()
            return
    raise AuthenticationRequired()


async def require_write(
    request: Request, credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)]
) -> None:
    settings: Settings = request.app.state.settings
    authorize(settings, credentials.credentials if credentials else None, write=True)
    redis = cast(Redis | None, request.app.state.redis)
    if redis is None or not settings.device_write_limit:
        return
    peer = request.client.host if request.client else "unknown"
    try:
        allowed = await allow_device_write(
            redis, f"zhivai:limit:device-write:{peer}", limit=settings.device_write_limit
        )
    except RedisError as exc:
        if settings.is_prod:
            raise ServiceUnavailable() from exc
        return
    if not allowed:
        raise RateLimitExceeded()


def require_read(
    request: Request, credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)]
) -> None:
    token = credentials.credentials if credentials else request.cookies.get("zhivai_token")
    authorize(request.app.state.settings, token, write=False)
