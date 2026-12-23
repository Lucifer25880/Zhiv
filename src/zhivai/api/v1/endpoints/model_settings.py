"""百炼模型配置及显式连接测试。"""

import logging
from pathlib import Path
from typing import cast

from fastapi import APIRouter, Depends, Request
from openai import APIError, APIStatusError, AsyncOpenAI
from pydantic import BaseModel

from zhivai.api.deps import require_read, require_write
from zhivai.core.exceptions import ServiceUnavailable, ZhivError
from zhivai.core.model_settings import (
    BAILIAN_URL,
    ModelCredential,
    ModelSettingsInput,
    ModelSettingsView,
    persist_model_settings,
)
from zhivai.core.settings import Settings

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/model-settings", tags=["model settings"])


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
    message = "尚未保存百炼 API Key，请先输入密钥"
    status_code = 400


class ModelCatalog(BaseModel):
    models: list[str]


@router.post("/models", dependencies=[Depends(require_write)])
async def list_models(payload: ModelCredential, request: Request) -> ModelCatalog:
    try:
        key = payload.resolve(cast(Settings, request.app.state.settings))
    except ValueError as exc:
        raise ModelKeyRequired() from exc
    try:
        async with AsyncOpenAI(
            base_url=BAILIAN_URL, api_key=key.get_secret_value(), timeout=15, max_retries=0
        ) as client:
            page = await client.models.list()
            return ModelCatalog(models=sorted({model.id async for model in page}))
    except APIError as exc:
        raise ServiceUnavailable() from exc


@router.get("", dependencies=[Depends(require_read)])
def get_model_settings(request: Request) -> ModelSettingsView:
    return ModelSettingsView.from_settings(request.app.state.settings)


@router.put("", dependencies=[Depends(require_write)])
async def save_model_settings(payload: ModelSettingsInput, request: Request) -> ModelSettingsView:
    try:
        updated = payload.apply(cast(Settings, request.app.state.settings))
    except ValueError as exc:
        raise ModelKeyRequired() from exc
    try:
        persist_model_settings(cast(Path, request.app.state.model_settings_path), updated)
    except OSError as exc:
        logger.warning("model settings persistence failed type=%s", type(exc).__name__)
        raise ServiceUnavailable() from exc
    request.app.state.settings = updated
    return ModelSettingsView.from_settings(updated)


def _failure(model: str, exc: APIError) -> CheckResult:
    status = exc.status_code if isinstance(exc, APIStatusError) else None
    return CheckResult(ok=False, model=model, http_status=status, error="模型接口调用失败")


@router.post("/test", dependencies=[Depends(require_write)])
async def test_model_settings(payload: ModelSettingsInput, request: Request) -> ConnectionTest:
    try:
        settings = payload.apply(cast(Settings, request.app.state.settings))
    except ValueError as exc:
        raise ModelKeyRequired() from exc
    assert (
        settings.llm_api_key is not None
        and settings.llm_model is not None
        and settings.embedding_model is not None
    )
    async with AsyncOpenAI(
        base_url=settings.llm_base_url,
        api_key=settings.llm_api_key.get_secret_value(),
        timeout=15,
        max_retries=0,
    ) as client:
        try:
            response = await client.chat.completions.create(
                model=settings.llm_model,
                messages=[{"role": "user", "content": "Call connection_check."}],
                tools=[
                    {
                        "type": "function",
                        "function": {
                            "name": "connection_check",
                            "description": "Model connectivity test",
                            "parameters": {"type": "object", "properties": {}},
                        },
                    }
                ],
                tool_choice={"type": "function", "function": {"name": "connection_check"}},
                temperature=0,
                max_tokens=64,
                extra_body={"enable_thinking": False} if settings.llm_model.startswith("qwen") else None,
            )
            ok = bool(response.choices and response.choices[0].message.tool_calls)
            chat = CheckResult(
                ok=ok,
                model=settings.llm_model,
                tokens=response.usage.total_tokens if response.usage else None,
                error=None if ok else "模型没有返回工具调用",
            )
        except APIError as exc:
            chat = _failure(settings.llm_model, exc)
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
