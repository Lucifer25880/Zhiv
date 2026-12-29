"""工具调用的厂商无关消息契约。"""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal, Protocol

from zhivai.llm.contracts import Message, Usage


@dataclass(frozen=True, slots=True)
class ToolDefinition:
    name: str
    description: str
    parameters: dict[str, object]


@dataclass(frozen=True, slots=True)
class ToolCall:
    id: str
    name: str
    arguments: str


@dataclass(frozen=True, slots=True)
class ToolTurn:
    text: str
    calls: tuple[ToolCall, ...] = ()
    finish_reason: str | None = None
    usage: Usage | None = None


@dataclass(frozen=True, slots=True)
class ToolResultMessage:
    call_id: str
    content: str


ToolMessage = Message | ToolTurn | ToolResultMessage


class ToolProvider(Protocol):
    async def turn(
        self,
        messages: Sequence[ToolMessage],
        tools: Sequence[ToolDefinition],
        *,
        choice: Literal["auto", "none"],
        max_tokens: int,
        stream: bool = False,
    ) -> ToolTurn: ...
