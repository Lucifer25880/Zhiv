"""配置管理：12-Factor 的最小实践。

规则只有三条：
1. 配置只从环境变量 / .env 读取，代码里不出现任何密钥或连接串。
2. 缺必填项时在**导入即失败**，而不是等到第一个请求。
3. 敏感值一律用 ``SecretStr``，避免 print/log 泄漏明文。
"""

from functools import lru_cache
from typing import Literal

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """应用配置。字段名即环境变量名（大小写不敏感）。"""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    app_name: str = "zhivai"
    env: Literal["dev", "test", "prod"] = "dev"
    debug: bool = False
    log_level: str = "INFO"

    # 数据库与缓存。第一阶段还不连库，但配置项先立好，
    # 这样 p1-13 / p1-17 接 MySQL 与 Redis 时不用改骨架。
    database_url: SecretStr = Field(alias="DATABASE_URL")
    redis_url: str = "redis://127.0.0.1:6379/0"

    # 模型接入（阶段 2 起使用）
    llm_api_key: SecretStr | None = None

    @property
    def is_prod(self) -> bool:
        return self.env == "prod"


@lru_cache
def get_settings() -> Settings:
    """进程内只解析一次配置。

    测试里改完环境变量后调用 ``get_settings.cache_clear()`` 即可重新读取。
    """
    return Settings()
