"""运维问答、设备控制及流式响应入口。"""

import asyncio
import json
import logging
from collections.abc import AsyncGenerator
from contextlib import AsyncExitStack
from hashlib import sha256
from time import perf_counter
from typing import Annotated, cast

from anyio import CancelScope
from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse
from fastapi.security import HTTPAuthorizationCredentials
from openai import APIError, AsyncOpenAI
from pydantic import BaseModel, ConfigDict, StringConstraints, model_validator
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from starlette.types import Receive, Scope, Send

from zhivai.api.deps import require_read, require_write
from zhivai.core.exceptions import ServiceUnavailable, ZhivError
from zhivai.core.model_settings import ModelConfigurations
from zhivai.core.settings import Settings
from zhivai.embedding.openai_provider import OpenAIEmbeddingProvider
from zhivai.embedding.service import EmbeddingConfig, EmbeddingService
from zhivai.llm.gateway import model_provider
from zhivai.llm.provider_errors import ProviderError
from zhivai.services.chat import ChatEventSink, ChatResult, chat_with_tools
from zhivai.services.chat_history import ChatHistory, ChatId, ConversationView, ImportHistory
from zhivai.services.device_cache import DeviceCache
from zhivai.services.retrieval.service import RetrievalService
from zhivai.services.retrieval.store import FlatVectorStore
from zhivai.services.tools.device_status import device_count_tool, device_search_tool, device_status_tool
from zhivai.services.tools.knowledge import knowledge_tool
from zhivai.services.tools.registry import ToolExecution, ToolRegistry
from zhivai.services.tools.telemetry import (
    gateway_configure_tool,
    gateway_state_tool,
    simulation_tool,
    telemetry_tool,
)

router = APIRouter(prefix="/chat", tags=["chat"])
logger = logging.getLogger(__name__)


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


def _sse(event: str, payload: dict[str, object]) -> str:
    return f"event: {event}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"


class ChatStreamingResponse(StreamingResponse):
    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            with CancelScope(shield=True):
                await cast(AsyncGenerator[str, None], self.body_iterator).aclose()


@router.post("/stream", dependencies=[Depends(require_read)], response_class=StreamingResponse)
async def stream_chat(payload: ChatRequest, request: Request) -> StreamingResponse:
    factory = _factory(request)
    owner = _owner(request)
    conversation_id, turn_id = payload.conversation_id, payload.turn_id
    previous = None
    if conversation_id is not None and turn_id is not None:
        async with factory() as session:
            previous = await ChatHistory(session, owner).begin(conversation_id, turn_id, payload.message)

    async def events() -> AsyncGenerator[str, None]:
        if previous is not None:
            yield _sse("done", previous.model_dump(mode="json"))
            return

        queue: asyncio.Queue[tuple[str, dict[str, object]]] = asyncio.Queue()
        partial = ChatResult(answer="", tool_calls=[], step_limit_reached=False)
        started = perf_counter()
        first_delta: float | None = None
        settled = False

        def emit(event: str, data: dict[str, object]) -> None:
            nonlocal first_delta
            if event == "delta":
                if first_delta is None:
                    first_delta = perf_counter() - started
                partial.answer += str(data["text"])
            elif event == "reset":
                partial.answer = ""
            elif event == "tool_result":
                partial.tool_calls.append(ToolExecution.model_validate(data))
            queue.put_nowait((event, data))

        async def persist(
            result: ChatResult | None, error: str | None = None, *, cancelled: bool = False
        ) -> None:
            if conversation_id is not None and turn_id is not None:
                async with factory() as session:
                    await ChatHistory(session, owner).finish(
                        conversation_id, turn_id, result, error, cancelled=cancelled
                    )

        async def produce() -> None:
            nonlocal settled
            outcome = "failed"
            try:
                result = await _answer(payload.message, request, on_event=emit)
                await persist(result)
                settled = True
                outcome = "completed"
                emit("done", result.model_dump(mode="json"))
            except asyncio.CancelledError:
                outcome = "cancelled"
                raise
            except Exception as exc:
                message = (
                    exc.message if isinstance(exc, ZhivError) else "问答请求失败，请检查模型配置后重试。"
                )
                code = exc.code if isinstance(exc, ZhivError) else "CHAT_STREAM_FAILED"
                logger.warning("chat_stream_failed type=%s", type(exc).__name__)
                try:
                    await persist(partial, message)
                    settled = True
                finally:
                    emit("error", {"code": code, "message": message})
            finally:
                logger.info(
                    "chat_stream outcome=%s ttft_ms=%s duration_ms=%.0f",
                    outcome,
                    round(first_delta * 1000) if first_delta is not None else None,
                    (perf_counter() - started) * 1000,
                )

        worker = asyncio.create_task(produce())
        try:
            yield _sse("meta", {"conversation_id": conversation_id, "turn_id": turn_id})
            while True:
                try:
                    event, data = await asyncio.wait_for(queue.get(), timeout=1)
                except TimeoutError:
                    if worker.done():
                        await worker
                        break
                    yield ": heartbeat\n\n"
                    continue
                yield _sse(event, data)
                if event in {"done", "error"}:
                    break
        finally:
            with CancelScope(shield=True):
                if not worker.done():
                    worker.cancel()
                await asyncio.gather(worker, return_exceptions=True)
                if not settled:
                    await persist(partial, "已停止生成。", cancelled=True)

    return ChatStreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


async def _answer(message: str, request: Request, *, on_event: ChatEventSink | None = None) -> ChatResult:
    settings = await ModelConfigurations(request).get()
    if not settings.llm_model or not settings.llm_base_url or not settings.llm_api_key:
        raise ServiceUnavailable()
    factory = cast(async_sessionmaker[AsyncSession], request.app.state.session_factory)
    cache = cast(DeviceCache, request.app.state.device_cache)
    try:
        async with AsyncExitStack() as stack:

            def on_delta(text: str) -> None:
                if on_event is not None:
                    on_event("delta", {"text": text})

            provider = await stack.enter_async_context(
                model_provider(
                    settings.llm_provider,
                    settings.llm_model,
                    settings.llm_api_key.get_secret_value(),
                    on_delta=on_delta,
                    openai_client=AsyncOpenAI,
                    request_id=getattr(request.state, "request_id", None),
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

            async with asyncio.timeout(120):
                return await chat_with_tools(
                    provider,
                    tools,
                    message,
                    stream=on_event is not None,
                    gateway_mode=gateway is not None,
                    on_event=on_event,
                )
    except TimeoutError as exc:
        raise ProviderError("timeout", retryable=True) from exc
    except (APIError, ValueError) as exc:
        raise ServiceUnavailable() from exc
