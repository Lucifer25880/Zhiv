"""百炼模型配置及会话内存存储。"""

from asyncio import TimerHandle, get_running_loop
from hashlib import sha256
from secrets import token_urlsafe
from typing import Annotated, Literal, Self

from fastapi import Request, Response
from pydantic import BaseModel, ConfigDict, SecretStr, StringConstraints, field_validator, model_validator

from zhivai.core.settings import Settings

BAILIAN_URL = "https://dashscope.aliyuncs.com/compatible-mode/v1"
ChatModel = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, min_length=1, max_length=160, pattern=r"^[A-Za-z0-9][A-Za-z0-9._:/-]*$"
    ),
]
EmbeddingModel = Literal["text-embedding-v4"]


class ModelCredential(BaseModel):
    model_config = ConfigDict(extra="forbid")
    api_key: SecretStr | None = None
    use_saved_key: bool = False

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

    @model_validator(mode="after")
    def validate_choice(self) -> Self:
        if (self.api_key is None) == (not self.use_saved_key):
            raise ValueError("请选择已保存的密钥或输入新密钥")
        return self

    def resolve(self, settings: Settings) -> SecretStr:
        if self.api_key is not None:
            return self.api_key
        if settings.llm_base_url == BAILIAN_URL and settings.llm_api_key:
            return settings.llm_api_key
        raise ValueError("尚未保存百炼 API Key")


class ModelSettingsInput(ModelCredential):
    chat_model: ChatModel
    embedding_model: EmbeddingModel = "text-embedding-v4"

    def apply(self, settings: Settings) -> Settings:
        key = self.resolve(settings)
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
            chat_model=settings.llm_model if configured and settings.llm_model else "qwen-plus",
            key_configured=configured,
        )


SESSION_COOKIE = "zhivai_model_session"
SESSION_TTL = 8 * 60 * 60


class ModelSessions:
    def __init__(self) -> None:
        self.entries: dict[str, tuple[str, Settings, TimerHandle]] = {}

    def get(self, request: Request) -> Settings:
        session_id = request.cookies.get(SESSION_COOKIE, "")
        entry = self.entries.get(session_id)
        if entry and entry[0] == self._owner(request):
            return entry[1]
        base: Settings = request.app.state.settings
        return base.model_copy(update={"llm_api_key": None, "embedding_api_key": None})

    def save(self, request: Request, response: Response, settings: Settings) -> None:
        previous_id = request.cookies.get(SESSION_COOKIE, "")
        previous = self.entries.get(previous_id)
        if previous and previous[0] == self._owner(request):
            self.discard(previous_id)
        session_id = token_urlsafe(32)
        timer = get_running_loop().call_later(SESSION_TTL, self.discard, session_id)
        self.entries[session_id] = (self._owner(request), settings, timer)
        response.set_cookie(
            SESSION_COOKIE,
            session_id,
            httponly=True,
            samesite="strict",
            secure=settings.is_prod or request.url.scheme == "https",
            path="/api/v1",
        )

    def discard(self, session_id: str) -> None:
        entry = self.entries.pop(session_id, None)
        if entry:
            entry[2].cancel()

    def clear(self, request: Request, response: Response) -> None:
        session_id = request.cookies.get(SESSION_COOKIE, "")
        entry = self.entries.get(session_id)
        if entry and entry[0] == self._owner(request):
            self.discard(session_id)
        response.delete_cookie(SESSION_COOKIE, path="/api/v1")

    def close(self) -> None:
        for session_id in list(self.entries):
            self.discard(session_id)

    @staticmethod
    def _owner(request: Request) -> str:
        scheme, _, value = request.headers.get("authorization", "").partition(" ")
        token = value if scheme.lower() == "bearer" else request.cookies.get("zhivai_token", "")
        return sha256(token.encode()).hexdigest()


def model_sessions(request: Request) -> ModelSessions:
    sessions: ModelSessions = request.app.state.model_sessions
    return sessions
