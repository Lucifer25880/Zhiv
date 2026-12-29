"""Provider factory and bounded retries for model turns."""

import asyncio
import logging
import random
from collections.abc import AsyncIterator, Callable, Sequence
from contextlib import asynccontextmanager
from time import perf_counter
from typing import Literal

import httpx
from openai import AsyncOpenAI

from zhivai.llm.anthropic_tools import AnthropicToolProvider
from zhivai.llm.contracts import Capability
from zhivai.llm.openai_tools import OpenAIToolProvider
from zhivai.llm.provider_errors import ProviderError, classify_error
from zhivai.llm.providers import PROVIDERS, ProviderId
from zhivai.llm.tool_contracts import ToolDefinition, ToolMessage, ToolProvider, ToolTurn

logger = logging.getLogger(__name__)
MODEL_TIMEOUT = httpx.Timeout(30, connect=10)


class RetryingToolProvider:
    def __init__(
        self,
        provider: ToolProvider,
        name: ProviderId,
        model: str,
        cap: Capability,
        *,
        attempts: int = 3,
        request_id: str | None = None,
    ) -> None:
        self.provider, self.name, self.model, self.cap = provider, name, model, cap
        self.attempts = attempts
        self.request_id = request_id
        self.visible_delta = False

    async def turn(
        self,
        messages: Sequence[ToolMessage],
        tools: Sequence[ToolDefinition],
        *,
        choice: Literal["auto", "none"],
        max_tokens: int,
        stream: bool = False,
    ) -> ToolTurn:
        if max_tokens <= 0 or (self.cap.max_output_tokens and max_tokens > self.cap.max_output_tokens):
            raise ProviderError("invalid_request")
        if stream and not self.cap.supports_stream:
            raise ProviderError("invalid_request")
        if tools and self.cap.supports_tools is False:
            tools = ()
        self.visible_delta = False
        started = perf_counter()
        try:
            async with asyncio.timeout(120):
                for attempt in range(self.attempts):
                    try:
                        result = await self.provider.turn(
                            messages, tools, choice=choice, max_tokens=max_tokens, stream=stream
                        )
                        usage = result.usage
                        logger.info(
                            "llm_call provider=%s model=%s retry_count=%d elapsed_ms=%.0f "
                            "input_tokens=%s output_tokens=%s cached_tokens=%s request_id=%s",
                            self.name,
                            self.model,
                            attempt,
                            (perf_counter() - started) * 1000,
                            usage.prompt_tokens if usage else None,
                            usage.completion_tokens if usage else None,
                            usage.cached_tokens if usage else None,
                            self.request_id,
                        )
                        return result
                    except Exception as exc:
                        error = classify_error(exc)
                        logger.warning(
                            "llm_call provider=%s model=%s retry_count=%s error=%s "
                            "elapsed_ms=%.0f request_id=%s",
                            self.name,
                            self.model,
                            attempt,
                            error.kind,
                            (perf_counter() - started) * 1000,
                            self.request_id,
                        )
                        if not error.retryable or self.visible_delta or attempt + 1 == self.attempts:
                            raise error from exc
                        delay = (
                            error.retry_after
                            if error.retry_after is not None
                            else min(8, 0.4 * 2**attempt) * (0.5 + random.SystemRandom().random())
                        )
                        await asyncio.sleep(delay)
        except TimeoutError as exc:
            raise ProviderError("timeout", retryable=True) from exc
        raise ProviderError("server")


@asynccontextmanager
async def model_provider(
    provider: ProviderId,
    model: str,
    api_key: str,
    *,
    on_delta: Callable[[str], None] | None = None,
    openai_client: type[AsyncOpenAI] = AsyncOpenAI,
    request_id: str | None = None,
) -> AsyncIterator[RetryingToolProvider]:
    spec = PROVIDERS[provider]

    def delta(text: str) -> None:
        wrapped.visible_delta = True
        if on_delta:
            on_delta(text)

    if spec.kind == "anthropic":
        async with httpx.AsyncClient(
            base_url=spec.base_url + "/",
            headers={"x-api-key": api_key, "anthropic-version": "2023-06-01"},
            timeout=MODEL_TIMEOUT,
        ) as client:
            wrapped = RetryingToolProvider(
                AnthropicToolProvider(client, model, delta),
                provider,
                model,
                spec.capabilities,
                request_id=request_id,
            )
            yield wrapped
    else:
        async with openai_client(
            base_url=spec.base_url, api_key=api_key, timeout=MODEL_TIMEOUT, max_retries=0
        ) as sdk_client:
            extra: dict[str, object] | None = (
                {"thinking": {"type": "disabled"}} if provider == "deepseek" else None
            )
            wrapped = RetryingToolProvider(
                OpenAIToolProvider(sdk_client, model, delta, extra_body=extra),
                provider,
                model,
                spec.capabilities,
                request_id=request_id,
            )
            yield wrapped
