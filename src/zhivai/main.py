"""应用入口。

``uv run uvicorn zhivai.main:app --reload``
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from zhivai import __version__
from zhivai.api.v1.router import api_router
from zhivai.core.settings import get_settings


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """启动与关闭钩子。

    阶段 1 只做配置校验的"最后一道门"：配置在 import 时已解析过一次，
    这里再确认一遍，保证拿到的是同一个实例。
    """
    settings = get_settings()
    app.state.settings = settings
    yield
    # 阶段 2 起在这里关闭 HTTP 客户端；阶段 3 起在这里释放连接池。


def create_app() -> FastAPI:
    # 提前触发一次配置解析：缺必填项时在建 app 阶段就崩，
    # 而不是等到第一个请求进来才 500。
    get_settings()
    app = FastAPI(
        title="ZhivAI 智维 Agent API",
        description="企业级智能运维 Agent 平台后端",
        version=__version__,
        lifespan=lifespan,
        docs_url="/docs",
        redoc_url=None,
        openapi_url="/openapi.json",
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],  # Vite 开发服务器
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.include_router(api_router, prefix="/api/v1")
    return app


app = create_app()
