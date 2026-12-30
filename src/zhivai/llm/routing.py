"""Conservative routing and usage pricing for operational questions."""

import json
import re
from collections import OrderedDict
from collections.abc import Callable, Sequence
from decimal import Decimal
from time import monotonic
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from zhivai.llm.contracts import Message, Usage
from zhivai.llm.gateway import RetryingToolProvider
from zhivai.llm.provider_errors import ProviderError
from zhivai.llm.providers import ProviderId
from zhivai.llm.tool_contracts import ToolDefinition, ToolMessage, ToolResultMessage, ToolTurn


class TokenPrice(BaseModel):
    model_config = ConfigDict(extra="forbid")
    input_usd: Decimal = Field(ge=0, le=100000, allow_inf_nan=False)
    output_usd: Decimal = Field(ge=0, le=100000, allow_inf_nan=False)
    cached_input_usd: Decimal | None = Field(None, ge=0, le=100000, allow_inf_nan=False)

    def cost(self, usage: Usage) -> Decimal:
        cached = min(usage.cached_tokens, usage.prompt_tokens)
        rate = self.cached_input_usd if self.cached_input_usd is not None else self.input_usd
        return (
            (usage.prompt_tokens - cached) * self.input_usd
            + cached * rate
            + usage.completion_tokens * self.output_usd
        ) / Decimal(1_000_000)


class RoutingConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool = False
    fast_provider: ProviderId = "bailian"
    fast_model: str = Field("", max_length=160, pattern=r"^[A-Za-z0-9._:/-]*$")
    fast_supports_tools: bool = False
    fast_context_window: int | None = Field(None, ge=2048, le=2_000_000)
    primary_price: TokenPrice | None = None
    fast_price: TokenPrice | None = None
    request_token_limit: int = Field(64000, ge=2048, le=2_000_000)
    daily_token_limit: int = Field(0, ge=0, le=2_000_000_000)

    @model_validator(mode="after")
    def validate_fast(self) -> Self:
        if self.enabled and not self.fast_model:
            raise ValueError("启用路由时必须填写快速模型")
        return self


def select_route(question: str, config: RoutingConfig) -> Literal["primary", "fast_static", "fast_count"]:
    if not config.enabled:
        return "primary"
    text = re.sub(r"[\s？?！!。]", "", question)
    if text in {"你好", "您好", "hello", "hi", "你是谁", "你能做什么"}:
        return "fast_static"
    if config.fast_supports_tools and re.fullmatch(
        r"(?:当前|现在)?(?:接入的)?(?:一共|共有|总共)?(?:有)?(?:多少台设备(?:在线|离线|正在运行|已停止)?|设备(?:总数|数量|有多少台))",
        text,
    ):
        return "fast_count"
    return "primary"


def _valid_count(turn: ToolTurn) -> bool:
    if (
        len(turn.calls) != 1
        or turn.finish_reason != "tool_calls"
        or turn.calls[0].name != "count_devices_by_status"
    ):
        return False
    try:
        return json.loads(turn.calls[0].arguments) in ({}, {"workshop": None})
    except ValueError:
        return False


def _count_answer_valid(messages: Sequence[ToolMessage], answer: str) -> bool:
    question = next(
        (message.content for message in messages if isinstance(message, Message) and message.role == "user"),
        "",
    )
    feedback = next(
        (message for message in reversed(messages) if isinstance(message, ToolResultMessage)), None
    )
    if feedback is None:
        return False
    try:
        result = json.loads(feedback.content)["data"]
        expected = (
            result["counts"]["online"]
            if "在线" in question or "运行" in question
            else result["counts"]["offline"]
            if "离线" in question or "停止" in question
            else result["total"]
        )
        return str(expected) in re.findall(r"\d+", answer)
    except (ValueError, KeyError, TypeError):
        return False


class RoutedProvider:
    def __init__(
        self,
        primary: RetryingToolProvider,
        fast: RetryingToolProvider | None,
        route: str,
        *,
        on_delta: Callable[[str], None],
    ) -> None:
        self.primary, self.fast, self.route, self.on_delta = primary, fast, route, on_delta
        self.first = True
        self.active = fast if route != "primary" and fast is not None else primary

    async def turn(
        self,
        messages: Sequence[ToolMessage],
        tools: Sequence[ToolDefinition],
        *,
        choice: Literal["auto", "none"],
        max_tokens: int,
        stream: bool = False,
    ) -> ToolTurn:
        if self.active is self.primary:
            return await self.active.turn(
                messages, tools, choice=choice, max_tokens=max_tokens, stream=stream
            )
        if not self.first:
            try:
                turn = await self.active.turn(
                    messages,
                    [tool for tool in tools if tool.name == "count_devices_by_status"],
                    choice="none",
                    max_tokens=min(max_tokens, 512),
                    stream=False,
                )
                if (
                    not turn.calls
                    and turn.finish_reason == "stop"
                    and _count_answer_valid(messages, turn.text)
                ):
                    if stream:
                        self.on_delta(turn.text)
                    return turn
            except ProviderError:
                pass
            self.active = self.primary
            self.route = "fallback_primary"
            self.primary.route_reason = self.route
            turn = await self.primary.turn(
                messages,
                [tool for tool in tools if tool.name == "count_devices_by_status"],
                choice="none",
                max_tokens=max_tokens,
                stream=stream,
            )
            if turn.calls:
                raise ProviderError("invalid_response")
            return turn
        self.first = False
        selected = (
            [tool for tool in tools if tool.name == "count_devices_by_status"]
            if self.route == "fast_count"
            else []
        )
        try:
            turn = await self.active.turn(
                messages, selected, choice=choice, max_tokens=min(max_tokens, 512), stream=False
            )
            valid = _valid_count(turn) if selected else bool(turn.text.strip()) and not turn.calls
            if valid:
                if stream and turn.text and not turn.calls:
                    self.on_delta(turn.text)
                return turn
        except ProviderError:
            pass
        self.active = self.primary
        self.route = "fallback_primary"
        self.primary.route_reason = self.route
        return await self.primary.turn(messages, tools, choice=choice, max_tokens=max_tokens, stream=stream)


_static_cache: OrderedDict[tuple[str, ...], tuple[float, str]] = OrderedDict()


def cached_static(key: tuple[str, ...]) -> str | None:
    item = _static_cache.get(key)
    if item is None:
        return None
    if item[0] < monotonic():
        del _static_cache[key]
        return None
    _static_cache.move_to_end(key)
    return item[1]


def cache_static(key: tuple[str, ...], answer: str) -> None:
    _static_cache[key] = (monotonic() + 600, answer)
    _static_cache.move_to_end(key)
    while len(_static_cache) > 256:
        _static_cache.popitem(last=False)
