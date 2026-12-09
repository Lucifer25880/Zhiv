"""共享 fixture。

``tests/`` 下的测试默认不读仓库里的 .env，
避免"本地能过、CI 不过"这类环境耦合问题。
"""

import os
from collections.abc import AsyncIterator, Iterator

import pytest
from httpx import ASGITransport, AsyncClient

# 必须在 import zhivai 之前设置：Settings 在导入期就会读取环境变量。
os.environ.setdefault("DATABASE_URL", "mysql+asyncmy://zhivai:dev@127.0.0.1:3306/zhivai_test")
os.environ.setdefault("ENV", "test")


@pytest.fixture(scope="session", autouse=True)
def _isolate_env() -> Iterator[None]:
    """确保测试进程不会意外读到真实 .env。"""
    from zhivai.core.settings import get_settings

    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture
async def client() -> AsyncIterator[AsyncClient]:
    """不启动真实端口的 ASGI 客户端。"""
    from zhivai.main import create_app

    app = create_app()
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac
