"""可替换的文本模型接口，业务层无需依赖厂商 SDK。"""

from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Literal, Protocol


@dataclass(frozen=True, slots=True)
class Message:
    role: Literal["system", "user", "assistant"]
    content: str


@dataclass(frozen=True, slots=True)
class Capability:
    context_window: int | None = None
    supports_stream: bool = True
    supports_tools: bool | None = None
    supports_json: bool | None = None
    supports_vision: bool | None = None
    supports_parallel_tools: bool | None = None
    max_output_tokens: int | None = None


@dataclass(frozen=True, slots=True)
class Usage:
    prompt_tokens: int
    completion_tokens: int
    cached_tokens: int = 0

    def __post_init__(self) -> None:
        if self.prompt_tokens < 0 or self.completion_tokens < 0:
            raise ValueError("token 用量不能为负数")

    @property
    def total_tokens(self) -> int:
        return self.prompt_tokens + self.completion_tokens

    def cost_usd(self, input_per_million: Decimal, output_per_million: Decimal) -> Decimal:
        rates = (input_per_million, output_per_million)
        if any(not rate.is_finite() or rate < 0 for rate in rates):
            raise ValueError("token 单价必须为有限的非负数")
        return (
            self.prompt_tokens * input_per_million + self.completion_tokens * output_per_million
        ) / Decimal(1_000_000)


@dataclass(frozen=True, slots=True)
class Completion:
    model: str
    text: str
    finish_reason: str | None = None
    usage: Usage | None = None


class LLMProvider(Protocol):
    name: str
    cap: Capability

    async def chat(self, messages: Sequence[Message], *, max_tokens: int) -> Completion: ...

    def stream(self, messages: Sequence[Message], *, max_tokens: int) -> AsyncIterator[Completion]: ...
