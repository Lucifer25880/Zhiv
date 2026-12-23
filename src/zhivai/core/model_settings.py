"""服务端保存百炼模型配置，密钥只在写入时接受。"""

import json
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, SecretStr, field_validator

from zhivai.core.settings import Settings

BAILIAN_URL = "https://dashscope.aliyuncs.com/compatible-mode/v1"
ChatModel = Literal["qwen-plus", "qwen-flash"]
EmbeddingModel = Literal["text-embedding-v4"]


class ModelSettingsInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    api_key: SecretStr | None = None
    chat_model: ChatModel
    embedding_model: EmbeddingModel = "text-embedding-v4"

    @field_validator("api_key")
    @classmethod
    def validate_key(cls, value: SecretStr | None) -> SecretStr | None:
        if value is None:
            return None
        raw = value.get_secret_value().strip()
        if (
            not raw
            or len(raw) > 512
            or not raw.isascii()
            or any(not x.isalnum() and x not in "-._" for x in raw)
        ):
            raise ValueError("API Key 格式无效")
        return SecretStr(raw)

    def apply(self, settings: Settings) -> Settings:
        key = self.api_key
        if key is None and settings.llm_base_url == BAILIAN_URL:
            key = settings.llm_api_key
        if key is None:
            raise ValueError("请填写百炼 API Key")
        return settings.model_copy(
            update={
                "llm_api_key": key,
                "llm_base_url": BAILIAN_URL,
                "llm_model": self.chat_model,
                "llm_context_window": None,
                "llm_input_price_usd": None,
                "llm_output_price_usd": None,
                "embedding_api_key": key,
                "embedding_base_url": BAILIAN_URL,
                "embedding_model": self.embedding_model,
                "embedding_dimensions": 1024,
                "embedding_request_dimensions": True,
                "embedding_batch_size": 10,
                "embedding_revision": "v1",
                "embedding_query_prefix": "",
                "embedding_document_prefix": "",
            }
        )


class ModelSettingsView(BaseModel):
    chat_model: ChatModel
    embedding_model: EmbeddingModel = "text-embedding-v4"
    key_configured: bool
    base_url: str = BAILIAN_URL
    chat_models: tuple[ChatModel, ...] = ("qwen-plus", "qwen-flash")
    embedding_dimensions: int = 1024

    @classmethod
    def from_settings(cls, settings: Settings) -> Self:
        configured = settings.llm_base_url == BAILIAN_URL and bool(settings.llm_api_key)
        return cls(
            chat_model="qwen-flash" if settings.llm_model == "qwen-flash" else "qwen-plus",
            key_configured=configured,
        )


def persist_model_settings(path: Path, settings: Settings) -> None:
    if settings.llm_api_key is None or settings.embedding_api_key is None:
        raise ValueError("模型密钥缺失")
    values = {
        "LLM_API_KEY": settings.llm_api_key.get_secret_value(),
        "LLM_BASE_URL": settings.llm_base_url,
        "LLM_MODEL": settings.llm_model,
        "LLM_CONTEXT_WINDOW": "",
        "LLM_INPUT_PRICE_USD": "",
        "LLM_OUTPUT_PRICE_USD": "",
        "EMBEDDING_API_KEY": settings.embedding_api_key.get_secret_value(),
        "EMBEDDING_BASE_URL": settings.embedding_base_url,
        "EMBEDDING_MODEL": settings.embedding_model,
        "EMBEDDING_DIMENSIONS": str(settings.embedding_dimensions),
        "EMBEDDING_REQUEST_DIMENSIONS": "true",
        "EMBEDDING_BATCH_SIZE": str(settings.embedding_batch_size),
        "EMBEDDING_REVISION": settings.embedding_revision,
        "EMBEDDING_QUERY_PREFIX": settings.embedding_query_prefix,
        "EMBEDDING_DOCUMENT_PREFIX": settings.embedding_document_prefix,
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary: Path | None = None
    try:
        with NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent, prefix=".env.model.", delete=False
        ) as file:
            temporary = Path(file.name)
            file.writelines(
                f"{name}={json.dumps(value, ensure_ascii=False)}\n" for name, value in values.items()
            )
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
