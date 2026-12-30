"""配置管理：12-Factor 的最小实践。

规则只有三条：
1. 配置只从环境变量 / .env 读取，代码里不出现任何密钥或连接串。
2. 缺必填项时在**导入即失败**，而不是等到第一个请求。
3. 敏感值一律用 ``SecretStr``，避免 print/log 泄漏明文。
"""

from decimal import Decimal
from functools import lru_cache
from typing import Literal, Self

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from zhivai.llm.providers import ProviderId


class Settings(BaseSettings):
    """应用配置。字段名即环境变量名（大小写不敏感）。"""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
        env_ignore_empty=True,
    )

    app_name: str = "zhivai"
    env: Literal["dev", "test", "prod"] = "dev"
    debug: bool = False
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"

    database_url: SecretStr = Field(alias="DATABASE_URL")
    redis_url: str = "redis://127.0.0.1:6379/0"
    device_gateway_url: str | None = None
    device_cache_ttl: int = Field(30, gt=0, le=3600)
    device_write_limit: int = Field(120, ge=0, le=10000)
    device_read_token: SecretStr | None = None
    device_write_token: SecretStr | None = None

    # 模型接入（阶段 2 起使用）
    llm_api_key: SecretStr | None = None
    llm_provider: ProviderId = "bailian"
    llm_base_url: str | None = None
    llm_model: str | None = None
    llm_context_window: int | None = Field(None, gt=0)
    llm_stream_usage: bool = True
    llm_input_price_usd: Decimal | None = Field(None, ge=0, allow_inf_nan=False)
    llm_output_price_usd: Decimal | None = Field(None, ge=0, allow_inf_nan=False)
    llm_global_daily_tokens: int = Field(0, ge=0, le=2_000_000_000)

    embedding_api_key: SecretStr | None = None
    embedding_base_url: str | None = None
    embedding_model: str | None = None
    embedding_revision: str = "v1"
    embedding_dimensions: int = Field(1024, gt=0)
    embedding_request_dimensions: bool = True
    embedding_query_prefix: str = ""
    embedding_document_prefix: str = ""
    embedding_batch_size: int = Field(32, ge=1, le=2048)
    embedding_cache_size: int = Field(1024, ge=0)

    @property
    def is_prod(self) -> bool:
        return self.env == "prod"

    @model_validator(mode="after")
    def validate_auth(self) -> Self:
        if self.is_prod and (
            not self.device_write_token or not self.redis_url or self.redis_url == "disabled"
        ):
            raise ValueError("prod 环境必须配置 DEVICE_WRITE_TOKEN 和 REDIS_URL")
        if self.device_read_token and self.device_read_token == self.device_write_token:
            raise ValueError("读写令牌必须不同")
        return self


@lru_cache
def get_settings() -> Settings:
    """进程内只解析一次配置。

    测试里改完环境变量后调用 ``get_settings.cache_clear()`` 即可重新读取。
    """
    return Settings()
