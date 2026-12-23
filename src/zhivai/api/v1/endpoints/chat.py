"""只读运维问答入口。"""

from contextlib import AsyncExitStack
from typing import Annotated, cast

from fastapi import APIRouter, Depends, Request
from openai import APIError, AsyncOpenAI
from pydantic import BaseModel, ConfigDict, StringConstraints
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from zhivai.api.deps import require_read
from zhivai.core.exceptions import ServiceUnavailable
from zhivai.core.settings import Settings
from zhivai.embedding.openai_provider import OpenAIEmbeddingProvider
from zhivai.embedding.service import EmbeddingConfig, EmbeddingService
from zhivai.llm.openai_tools import OpenAIToolProvider
from zhivai.services.chat import ChatResult, chat_with_tools
from zhivai.services.device_cache import DeviceCache
from zhivai.services.retrieval.service import RetrievalService
from zhivai.services.retrieval.store import FlatVectorStore
from zhivai.services.tools.device_status import device_status_tool
from zhivai.services.tools.knowledge import knowledge_tool
from zhivai.services.tools.registry import ToolRegistry

router = APIRouter(prefix="/chat", tags=["chat"])


class ChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    message: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]


@router.post("", dependencies=[Depends(require_read)])
async def chat(payload: ChatRequest, request: Request) -> ChatResult:
    settings: Settings = request.app.state.settings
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
            tools = ToolRegistry([device_status_tool(factory, cache), knowledge_tool(retrieval)])
            return await chat_with_tools(
                OpenAIToolProvider(client, settings.llm_model), tools, payload.message
            )
    except (APIError, ValueError) as exc:
        raise ServiceUnavailable() from exc
