"""百炼模型配置及用户配置持久化。"""

from hashlib import sha256
from secrets import token_urlsafe
from typing import Annotated, Literal, Self, cast, get_args

from fastapi import Request, Response
from pydantic import BaseModel, ConfigDict, SecretStr, StringConstraints, field_validator, model_validator
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from zhivai.core.settings import Settings
from zhivai.db.models import ModelConfiguration
from zhivai.llm.providers import PROVIDERS, ProviderId
from zhivai.llm.routing import RoutingConfig

BAILIAN_URL = PROVIDERS["bailian"].base_url
ChatModel = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, min_length=1, max_length=160, pattern=r"^[A-Za-z0-9][A-Za-z0-9._:/-]*$"
    ),
]
EmbeddingModel = Literal["text-embedding-v4", "text-embedding-v3", "qwen3.7-text-embedding"]


class ModelCredential(BaseModel):
    model_config = ConfigDict(extra="forbid")
    api_key: SecretStr | None = None
    use_saved_key: bool = False
    provider: ProviderId = "bailian"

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
        if settings.llm_provider == self.provider and settings.llm_api_key:
            return settings.llm_api_key
        raise ValueError("尚未保存此服务商的 API Key")


class ModelSettingsInput(ModelCredential):
    chat_model: ChatModel
    embedding_model: EmbeddingModel = "text-embedding-v4"
    embedding_api_key: SecretStr | None = None

    @field_validator("embedding_api_key")
    @classmethod
    def validate_embedding_key(cls, value: SecretStr | None) -> SecretStr | None:
        return cls.validate_key(value)

    def apply(self, settings: Settings) -> Settings:
        key = self.resolve(settings)
        embedding_key = (
            key if self.provider == "bailian" else self.embedding_api_key or settings.embedding_api_key
        )
        return settings.model_copy(
            update={
                "llm_api_key": key,
                "llm_provider": self.provider,
                "llm_base_url": PROVIDERS[self.provider].base_url,
                "llm_model": self.chat_model,
                "llm_context_window": None,
                "llm_input_price_usd": None,
                "llm_output_price_usd": None,
                "embedding_api_key": embedding_key,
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
    chat_model: ChatModel | None = None
    embedding_model: EmbeddingModel = "text-embedding-v4"
    embedding_models: tuple[EmbeddingModel, ...] = get_args(EmbeddingModel)
    key_configured: bool
    base_url: str = BAILIAN_URL
    chat_models: tuple[ChatModel, ...] = ()
    embedding_dimensions: int = 1024
    provider: ProviderId = "bailian"
    providers: dict[ProviderId, str] = {key: spec.label for key, spec in PROVIDERS.items()}
    provider_urls: dict[ProviderId, str] = {key: spec.base_url for key, spec in PROVIDERS.items()}
    embedding_key_configured: bool = False

    @classmethod
    def from_settings(cls, settings: Settings) -> Self:
        configured = bool(settings.llm_api_key)
        return cls(
            chat_model=settings.llm_model if configured else None,
            embedding_model=cast(EmbeddingModel, settings.embedding_model)
            if configured
            else "text-embedding-v4",
            key_configured=configured,
            provider=settings.llm_provider if configured else "bailian",
            base_url=PROVIDERS[settings.llm_provider].base_url if configured else BAILIAN_URL,
            embedding_key_configured=bool(settings.embedding_api_key),
        )


CONFIG_COOKIE = "zhivai_model_profile"


class ModelConfigurations:
    def __init__(self, request: Request) -> None:
        self.request = request
        self.factory: async_sessionmaker[AsyncSession] = request.app.state.session_factory

    def _id(self, profile: str) -> str:
        scheme, _, value = self.request.headers.get("authorization", "").partition(" ")
        token = value if scheme.lower() == "bearer" else self.request.cookies.get("zhivai_token", "")
        return sha256(f"{profile}:{token}".encode()).hexdigest()

    def profile_id(self) -> str | None:
        profile = self.request.cookies.get(CONFIG_COOKIE)
        return self._id(profile) if profile else None

    async def routing(self) -> tuple[RoutingConfig, SecretStr | None]:
        profile = self.profile_id()
        if profile is not None:
            async with self.factory() as session:
                row = await session.get(ModelConfiguration, profile)
                if row is not None and row.routing is not None:
                    return RoutingConfig.model_validate(row.routing), SecretStr(
                        row.fast_api_key
                    ) if row.fast_api_key else None
        return RoutingConfig(), None

    async def save_routing(self, config: RoutingConfig, key: SecretStr | None) -> None:
        profile = self.profile_id()
        async with self.factory() as session:
            row = await session.get(ModelConfiguration, profile) if profile else None
            if row is None:
                raise ValueError("请先保存主模型配置")
            previous = RoutingConfig.model_validate(row.routing) if row.routing else RoutingConfig()
            retained = row.fast_api_key if previous.fast_provider == config.fast_provider else None
            selected_key = key.get_secret_value() if key else retained
            if config.enabled and config.fast_provider != row.provider and not selected_key:
                raise ValueError("快速模型使用其他服务商时需配置其 API Key")
            row.routing = config.model_dump(mode="json")
            row.fast_api_key = selected_key if config.enabled else None
            await session.commit()

    async def get(self) -> Settings:
        base: Settings = self.request.app.state.settings
        base = base.model_copy(update={"llm_api_key": None, "embedding_api_key": None})
        profile = self.request.cookies.get(CONFIG_COOKIE)
        if not profile:
            return base
        async with self.factory() as session:
            row = await session.get(ModelConfiguration, self._id(profile))
            if row is None:
                return base
            return ModelSettingsInput.model_validate(
                {
                    "api_key": SecretStr(row.api_key),
                    "chat_model": row.chat_model,
                    "embedding_model": row.embedding_model,
                    "provider": row.provider,
                    "embedding_api_key": row.embedding_api_key,
                }
            ).apply(base)

    async def save(self, response: Response, settings: Settings) -> None:
        assert settings.llm_api_key is not None and settings.llm_model is not None
        assert settings.embedding_model is not None
        profile = self.request.cookies.get(CONFIG_COOKIE) or token_urlsafe(32)
        async with self.factory() as session:
            row = await session.get(ModelConfiguration, self._id(profile))
            if row is None:
                row = ModelConfiguration(id=self._id(profile))
                session.add(row)
            elif row.provider != settings.llm_provider or row.chat_model != settings.llm_model:
                # A different primary model invalidates the saved price and routing comparison.
                row.routing = None
                row.fast_api_key = None
            row.api_key = settings.llm_api_key.get_secret_value()
            row.chat_model = settings.llm_model
            row.provider = settings.llm_provider
            row.embedding_api_key = (
                settings.embedding_api_key.get_secret_value()
                if settings.embedding_api_key and settings.llm_provider != "bailian"
                else None
            )
            row.embedding_model = settings.embedding_model
            await session.commit()
        response.set_cookie(
            CONFIG_COOKIE,
            profile,
            max_age=365 * 24 * 60 * 60,
            httponly=True,
            samesite="strict",
            secure=settings.is_prod or self.request.url.scheme == "https",
            path="/api/v1",
        )

    async def clear(self, response: Response) -> None:
        profile = self.request.cookies.get(CONFIG_COOKIE)
        if profile:
            async with self.factory() as session:
                row = await session.get(ModelConfiguration, self._id(profile))
                if row is not None:
                    await session.delete(row)
                    await session.commit()
        response.delete_cookie(CONFIG_COOKIE, path="/api/v1")
