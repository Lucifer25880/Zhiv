"""模型配置、目录和显式连接测试。"""

import httpx
from fastapi import APIRouter, Depends, Request, Response
from openai import APIError, APIStatusError, AsyncOpenAI
from pydantic import BaseModel, SecretStr, field_validator

from zhivai.api.deps import require_read, require_write
from zhivai.core.exceptions import ZhivError
from zhivai.core.model_settings import (
    BAILIAN_URL,
    ModelConfigurations,
    ModelCredential,
    ModelSettingsInput,
    ModelSettingsView,
)
from zhivai.llm.contracts import Message
from zhivai.llm.gateway import model_provider
from zhivai.llm.provider_errors import ProviderError, classify_error
from zhivai.llm.providers import PROVIDERS
from zhivai.llm.routing import RoutingConfig
from zhivai.llm.tool_contracts import ToolDefinition
from zhivai.llm.usage import daily_summary

router = APIRouter(prefix="/model-settings", tags=["model settings"])


class RoutingInput(RoutingConfig):
    fast_api_key: SecretStr | None = None

    @field_validator("fast_api_key")
    @classmethod
    def check_key(cls, value: SecretStr | None) -> SecretStr | None:
        return ModelCredential.validate_key(value)


@router.get("/routing", dependencies=[Depends(require_read)])
async def get_routing(request: Request) -> dict[str, object]:
    config, key = await ModelConfigurations(request).routing()
    return {**config.model_dump(mode="json"), "fast_key_configured": key is not None}


@router.put("/routing", dependencies=[Depends(require_write)])
async def save_routing(payload: RoutingInput, request: Request) -> dict[str, object]:
    configurations = ModelConfigurations(request)
    try:
        await configurations.save_routing(
            RoutingConfig.model_validate(payload.model_dump(exclude={"fast_api_key"})), payload.fast_api_key
        )
    except ValueError as exc:
        raise ModelKeyRequired(str(exc)) from exc
    return await get_routing(request)


@router.get("/usage", dependencies=[Depends(require_read)])
async def get_usage(request: Request) -> dict[str, object]:
    configurations = ModelConfigurations(request)
    return await daily_summary(configurations.factory, configurations.profile_id() or "unconfigured")


class CheckResult(BaseModel):
    ok: bool
    model: str
    tokens: int | None = None
    dimensions: int | None = None
    http_status: int | None = None
    error: str | None = None


class ConnectionTest(BaseModel):
    chat: CheckResult
    embedding: CheckResult


class ModelKeyRequired(ZhivError):
    code = "MODEL_KEY_REQUIRED"
    message = "尚未保存此服务商的 API Key，请先输入密钥"
    status_code = 400


class ModelCatalog(BaseModel):
    models: list[str]


@router.post("/models", dependencies=[Depends(require_write)])
async def list_models(payload: ModelCredential, request: Request) -> ModelCatalog:
    try:
        key = payload.resolve(await ModelConfigurations(request).get())
    except ValueError as exc:
        raise ModelKeyRequired() from exc
    try:
        spec = PROVIDERS[payload.provider]
        if spec.kind == "anthropic":
            async with httpx.AsyncClient(
                base_url=spec.base_url + "/",
                headers={"x-api-key": key.get_secret_value(), "anthropic-version": "2023-06-01"},
                timeout=15,
            ) as client:
                models: list[str] = []
                after_id = None
                while True:
                    response = await client.get("models", params={"after_id": after_id} if after_id else None)
                    response.raise_for_status()
                    data = response.json()
                    models.extend(item["id"] for item in data["data"])
                    if not data.get("has_more"):
                        return ModelCatalog(models=sorted(set(models)))
                    after_id = data["last_id"]
        async with AsyncOpenAI(
            base_url=spec.base_url, api_key=key.get_secret_value(), timeout=15, max_retries=0
        ) as client:
            page = await client.models.list()
            return ModelCatalog(models=sorted({model.id async for model in page}))
    except (APIError, httpx.HTTPError) as exc:
        raise classify_error(exc) from exc


@router.get("", dependencies=[Depends(require_read)])
async def get_model_settings(request: Request) -> ModelSettingsView:
    return ModelSettingsView.from_settings(await ModelConfigurations(request).get())


@router.put("", dependencies=[Depends(require_write)])
async def save_model_settings(
    payload: ModelSettingsInput, request: Request, response: Response
) -> ModelSettingsView:
    try:
        updated = payload.apply(await ModelConfigurations(request).get())
    except ValueError as exc:
        raise ModelKeyRequired() from exc
    await ModelConfigurations(request).save(response, updated)
    return ModelSettingsView.from_settings(updated)


@router.delete("", status_code=204, dependencies=[Depends(require_write)])
async def clear_model_settings(request: Request, response: Response) -> None:
    await ModelConfigurations(request).clear(response)


def _failure(model: str, exc: APIError) -> CheckResult:
    status = exc.status_code if isinstance(exc, APIStatusError) else None
    return CheckResult(ok=False, model=model, http_status=status, error="模型接口调用失败")


@router.post("/test", dependencies=[Depends(require_write)])
async def test_model_settings(payload: ModelSettingsInput, request: Request) -> ConnectionTest:
    try:
        settings = payload.apply(await ModelConfigurations(request).get())
    except ValueError as exc:
        raise ModelKeyRequired() from exc
    assert (
        settings.llm_api_key is not None
        and settings.llm_model is not None
        and settings.embedding_model is not None
    )
    try:
        async with model_provider(
            settings.llm_provider,
            settings.llm_model,
            settings.llm_api_key.get_secret_value(),
            openai_client=AsyncOpenAI,
        ) as provider:
            turn = await provider.turn(
                [Message("user", "Call the connection_check tool now.")],
                [
                    ToolDefinition(
                        "connection_check", "Model connectivity test", {"type": "object", "properties": {}}
                    )
                ],
                choice="auto",
                max_tokens=128,
            )
            ok = any(call.name == "connection_check" for call in turn.calls)
            chat = CheckResult(
                ok=ok,
                model=settings.llm_model,
                tokens=turn.usage.total_tokens if turn.usage else None,
                error=None if ok else "模型没有返回工具调用",
            )
    except ProviderError as exc:
        chat = CheckResult(
            ok=False, model=settings.llm_model, http_status=exc.upstream_status, error=exc.message
        )
    if not settings.embedding_api_key:
        return ConnectionTest(
            chat=chat,
            embedding=CheckResult(ok=False, model=settings.embedding_model, error="尚未配置百炼向量服务密钥"),
        )
    async with AsyncOpenAI(
        base_url=BAILIAN_URL, api_key=settings.embedding_api_key.get_secret_value(), timeout=15, max_retries=0
    ) as client:
        try:
            encoded = await client.embeddings.create(
                model=settings.embedding_model,
                input=["设备"],
                dimensions=settings.embedding_dimensions,
                encoding_format="float",
            )
            dimension = len(encoded.data[0].embedding) if encoded.data else 0
            ok = dimension == settings.embedding_dimensions
            embedding = CheckResult(
                ok=ok,
                model=settings.embedding_model,
                dimensions=dimension,
                tokens=encoded.usage.total_tokens,
                error=None if ok else "向量维度不符合配置",
            )
        except APIError as exc:
            embedding = _failure(settings.embedding_model, exc)
    return ConnectionTest(chat=chat, embedding=embedding)
