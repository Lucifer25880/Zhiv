"""为进程创建连接池，为请求创建独立会话。"""

from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine


def make_engine(database_url: str) -> AsyncEngine:
    url = make_url(database_url)
    if url.get_backend_name() == "mysql":
        return create_async_engine(
            url,
            hide_parameters=True,
            pool_pre_ping=True,
            pool_recycle=1800,
            pool_size=10,
            max_overflow=5,
            pool_timeout=3,
            connect_args={"connect_timeout": 2},
        )
    return create_async_engine(url, pool_pre_ping=True, hide_parameters=True)
