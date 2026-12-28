"""运维问答与模拟设备控制入口。"""

from contextlib import AsyncExitStack
from hashlib import sha256
from typing import Annotated, cast

from fastapi import APIRouter, Depends, Request
from fastapi.security import HTTPAuthorizationCredentials
from openai import APIError, AsyncOpenAI
from pydantic import BaseModel, ConfigDict, StringConstraints, model_validator
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from zhivai.api.deps import require_read, require_write
from zhivai.core.exceptions import ServiceUnavailable
from zhivai.core.model_settings import ModelConfigurations
from zhivai.core.settings import Settings
from zhivai.embedding.openai_provider import OpenAIEmbeddingProvider
from zhivai.embedding.service import EmbeddingConfig, EmbeddingService
from zhivai.llm.openai_tools import OpenAIToolProvider
from zhivai.services.chat import ChatResult, chat_with_tools
from zhivai.services.chat_history import ChatHistory, ChatId, ConversationView, ImportHistory
from zhivai.services.device_cache import DeviceCache
from zhivai.services.retrieval.service import RetrievalService
from zhivai.services.retrieval.store import FlatVectorStore
from zhivai.services.tools.device_status import device_count_tool, device_search_tool, device_status_tool
from zhivai.services.tools.knowledge import knowledge_tool
from zhivai.services.tools.registry import ToolRegistry
from zhivai.services.tools.telemetry import (
    gateway_configure_tool,
    gateway_state_tool,
    simulation_tool,
    telemetry_tool,
)

router = APIRouter(prefix="/chat", tags=["chat"])


class ChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    message: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]
    conversation_id: ChatId | None = None
    turn_id: ChatId | None = None

    @model_validator(mode="after")
    def validate_history_ids(self) -> "ChatRequest":
        if (self.conversation_id is None) != (self.turn_id is None):
            raise ValueError("会话 ID 与问答 ID 必须同时提供")
        return self


def _owner(request: Request) -> str:
    settings: Settings = request.app.state.settings
    if not settings.device_read_token and not settings.device_write_token:
        return "local"
    scheme, _, value = request.headers.get("authorization", "").partition(" ")
    key = value if scheme.lower() == "bearer" else request.cookies.get("zhivai_token", "")
    return sha256(key.encode()).hexdigest()


def _factory(request: Request) -> async_sessionmaker[AsyncSession]:
    return cast(async_sessionmaker[AsyncSession], request.app.state.session_factory)


@router.get("/conversations", dependencies=[Depends(require_read)])
async def list_conversations(request: Request) -> list[ConversationView]:
    async with _factory(request)() as session:
        return await ChatHistory(session, _owner(request)).list_conversations()


@router.put("/conversations/{conversation_id}", status_code=204, dependencies=[Depends(require_read)])
async def create_conversation(conversation_id: ChatId, request: Request) -> None:
    async with _factory(request)() as session:
        await ChatHistory(session, _owner(request)).create(conversation_id)


@router.delete("/conversations/{conversation_id}", status_code=204, dependencies=[Depends(require_read)])
async def delete_conversation(conversation_id: ChatId, request: Request) -> None:
    async with _factory(request)() as session:
        await ChatHistory(session, _owner(request)).remove(conversation_id)


@router.post("/conversations/import", status_code=204, dependencies=[Depends(require_read)])
async def import_conversations(payload: ImportHistory, request: Request) -> None:
    async with _factory(request)() as session:
        await ChatHistory(session, _owner(request)).import_history(payload.conversations)


@router.post("", dependencies=[Depends(require_read)])
async def chat(payload: ChatRequest, request: Request) -> ChatResult:
    if payload.conversation_id is None or payload.turn_id is None:
        return await _answer(payload.message, request)
    owner = _owner(request)
    factory = _factory(request)
    async with factory() as session:
        previous = await ChatHistory(session, owner).begin(
            payload.conversation_id, payload.turn_id, payload.message
        )
    if previous is not None:
        return previous
    try:
        result = await _answer(payload.message, request)
    except Exception:
        async with factory() as session:
            await ChatHistory(session, owner).finish(
                payload.conversation_id, payload.turn_id, None, "问答请求失败，请检查模型配置后重试。"
            )
        raise
    async with factory() as session:
        await ChatHistory(session, owner).finish(payload.conversation_id, payload.turn_id, result)
    return result


async def _answer(message: str, request: Request) -> ChatResult:
    settings = await ModelConfigurations(request).get()
    if not settings.llm_model or not settings.llm_base_url or not settings.llm_api_key:
        raise ServiceUnavailable()
    factory = cast(async_sessionmaker[AsyncSession], request.app.state.session_factory)
    cache = cast(DeviceCache, request.app.state.device_cache)
    try:
        async with AsyncExitStack() as stack:
            client = await stack.enter_async_context(
                AsyncOpenAI(
                    base_url=settings.llm_base_url,
                    api_key=settings.llm_api_key.get_secret_value(),
                    timeout=30,
                    max_retries=0,
                )
            )
            retrieval = None
            if settings.embedding_model and settings.embedding_base_url and settings.embedding_api_key:
                embedding_client = await stack.enter_async_context(
                    AsyncOpenAI(
                        base_url=settings.embedding_base_url,
                        api_key=settings.embedding_api_key.get_secret_value(),
                        timeout=30,
                        max_retries=2,
                    )
                )
                config = EmbeddingConfig(
                    settings.embedding_model,
                    settings.embedding_dimensions,
                    settings.embedding_revision,
                    settings.embedding_query_prefix,
                    settings.embedding_document_prefix,
                )
                encoder = EmbeddingService(
                    OpenAIEmbeddingProvider(
                        embedding_client, config, request_dimensions=settings.embedding_request_dimensions
                    ),
                    config,
                    batch_size=settings.embedding_batch_size,
                    cache_size=settings.embedding_cache_size,
                )
                retrieval = RetrievalService(encoder, FlatVectorStore(config))

            async def authorize_write() -> None:
                scheme, _, token = request.headers.get("authorization", "").partition(" ")
                credentials = (
                    HTTPAuthorizationCredentials(scheme=scheme, credentials=token)
                    if scheme.lower() == "bearer"
                    else None
                )
                await require_write(request, credentials)

            gateway = request.app.state.gateway
            specs = [
                device_status_tool(factory, cache, gateway),
                device_search_tool(factory, cache, gateway),
                device_count_tool(factory, gateway),
                knowledge_tool(retrieval, gateway_mode=gateway is not None),
                telemetry_tool(factory, cache, gateway),
                simulation_tool(factory, cache, authorize_write, gateway),
            ]
            if gateway is not None:
                specs.extend([gateway_state_tool(gateway), gateway_configure_tool(gateway, authorize_write)])
            tools = ToolRegistry(specs)
            return await chat_with_tools(
                OpenAIToolProvider(client, settings.llm_model),
                tools,
                message,
                gateway_mode=gateway is not None,
            )
    except (APIError, ValueError) as exc:
        raise ServiceUnavailable() from exc
