"""应用入口。

``uv run uvicorn zhivai.main:app --reload``
"""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import async_sessionmaker

from zhivai import __version__
from zhivai.api.errors import RequestContextMiddleware, install_error_handlers
from zhivai.api.v1.router import api_router
from zhivai.core.settings import Settings, get_settings
from zhivai.db.session import make_engine
from zhivai.llm.prompts import get_registry
from zhivai.services.device_cache import DeviceCache
from zhivai.services.device_gateway import DeviceGateway


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """连接按需建立，停机时释放资源。"""
    settings: Settings = app.state.settings
    logging.basicConfig(level=settings.log_level, format="%(levelname)s %(name)s %(message)s")
    engine = make_engine(settings.database_url.get_secret_value())
    app.state.engine = engine
    app.state.session_factory = async_sessionmaker(engine, expire_on_commit=False)
    redis = None
    gateway = (
        DeviceGateway(settings.device_gateway_url, app.state.session_factory)
        if settings.device_gateway_url
        else None
    )
    app.state.gateway = gateway
    try:
        if settings.redis_url and settings.redis_url != "disabled":
            redis = Redis.from_url(
                settings.redis_url, decode_responses=True, socket_timeout=1, socket_connect_timeout=1
            )
        app.state.redis = redis
        app.state.device_cache = DeviceCache(redis, ttl=settings.device_cache_ttl)
        if gateway is not None:
            await gateway.sync()
        yield
    finally:
        try:
            if gateway is not None:
                await gateway.close()
            if redis is not None:
                await redis.aclose()
        finally:
            await engine.dispose()


def create_app(settings: Settings | None = None) -> FastAPI:
    # 提前触发一次配置解析：缺必填项时在建 app 阶段就崩，
    # 而不是等到第一个请求进来才 500。
    settings = settings or get_settings()
    get_registry()
    app = FastAPI(
        title="ZhivAI 智维 Agent API",
        description="企业级智能运维 Agent 平台后端",
        version=__version__,
        lifespan=lifespan,
        docs_url="/docs",
        redoc_url=None,
        openapi_url="/openapi.json",
    )
    app.state.settings = settings
    app.dependency_overrides[get_settings] = lambda: app.state.settings
    app.add_middleware(RequestContextMiddleware)
    install_error_handlers(app)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],  # Vite 开发服务器
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.include_router(api_router, prefix="/api/v1")
    frontend = Path(__file__).resolve().parents[2] / "frontend" / "dist"
    if frontend.is_dir():
        app.mount("/", StaticFiles(directory=frontend, html=True), name="frontend")
    return app


app = create_app()
