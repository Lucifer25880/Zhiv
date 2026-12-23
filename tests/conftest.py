"""共享 fixture。

``tests/`` 下的测试默认不读仓库里的 .env，
避免"本地能过、CI 不过"这类环境耦合问题。
"""

import os
from collections.abc import AsyncIterator, Iterator

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncEngine

# 必须在 import zhivai 之前设置：Settings 在导入期就会读取环境变量。
os.environ.setdefault("DATABASE_URL", "mysql+asyncmy://zhivai:dev@127.0.0.1:3306/zhivai_test")
os.environ.setdefault("ENV", "test")


@pytest.fixture(scope="session", autouse=True)
def _isolate_env() -> Iterator[None]:
    """确保测试进程不会意外读到真实 .env。"""
    from zhivai.core.settings import Settings, get_settings

    previous_env_file = Settings.model_config.get("env_file")
    Settings.model_config["env_file"] = None
    get_settings.cache_clear()
    try:
        yield
    finally:
        Settings.model_config["env_file"] = previous_env_file
        get_settings.cache_clear()


@pytest.fixture
def app() -> FastAPI:
    from zhivai.core.settings import Settings
    from zhivai.main import create_app

    settings = Settings(DATABASE_URL="sqlite+aiosqlite:///:memory:", redis_url="", env="test", _env_file=None)
    return create_app(settings)


@pytest.fixture
async def client(app: FastAPI) -> AsyncIterator[AsyncClient]:
    """使用真实 SQL 会话和隔离的内存数据库。"""
    from zhivai.db.models import Base

    async with app.router.lifespan_context(app):
        engine: AsyncEngine = app.state.engine
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        transport = ASGITransport(app=app, raise_app_exceptions=False)
        async with AsyncClient(transport=transport, base_url="http://test") as ac:
            yield ac
