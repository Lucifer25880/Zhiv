"""文本 Token 计数和对话请求预算。"""

from collections.abc import Sequence
from dataclasses import dataclass
from functools import lru_cache

import tiktoken

from zhivai.llm.contracts import Message


@lru_cache(maxsize=32)
def _encoding(model: str) -> tuple[tiktoken.Encoding, bool]:
    try:
        return tiktoken.encoding_for_model(model), False
    except KeyError:
        return tiktoken.get_encoding("cl100k_base"), True


@dataclass(frozen=True, slots=True)
class TokenCount:
    tokens: int
    encoding: str
    estimated: bool


def count_tokens(text: str, model: str) -> TokenCount:
    encoder, estimated = _encoding(model)
    return TokenCount(len(encoder.encode_ordinary(text)), encoder.name, estimated)


def truncate_by_tokens(text: str, limit: int, model: str) -> str:
    if limit < 0:
        raise ValueError("Token 上限不能为负数")
    encoder, _ = _encoding(model)
    tokens = encoder.encode_ordinary(text)
    if len(tokens) <= limit:
        return text
    # 忽略截断后不完整的 UTF-8 字节，避免引入替代字符。
    return encoder.decode(tokens[:limit], errors="ignore")


@dataclass(frozen=True, slots=True)
class BudgetReport:
    system: int
    history: int
    retrieved: int
    question: int
    output: int
    framing: int
    window: int | None
    encoding: str
    estimated: bool = True

    @property
    def tokens_in(self) -> int:
        return self.system + self.history + self.retrieved + self.question + self.framing

    @property
    def remaining(self) -> int | None:
        return None if self.window is None else self.window - self.tokens_in - self.output

    @property
    def advice(self) -> str | None:
        if self.remaining is None or self.remaining >= 0:
            return None
        if self.history:
            return "先裁剪较早的完整对话轮次"
        if self.retrieved:
            return "减少检索片段"
        return "缩短系统提示、问题或预留输出"


def budget_report(
    model: str,
    *,
    window: int | None,
    system: str,
    history: Sequence[Message],
    retrieved: Sequence[str],
    question: str,
    output: int,
) -> BudgetReport:
    if (window is not None and window < 1) or output < 1:
        raise ValueError("上下文窗口和输出预算必须为正数")
    encoder, _ = _encoding(model)
    system_count = count_tokens(system, model).tokens
    question_count = count_tokens(question, model).tokens
    history_count = sum(count_tokens(message.content, model).tokens for message in history)
    retrieved_count = sum(count_tokens(text, model).tokens for text in retrieved)
    # Chat template 由提供商决定。每条消息的角色/边界及回答前缀采用近似开销。
    framing = 4 * (2 + len(history) + len(retrieved)) + 3
    return BudgetReport(
        system_count, history_count, retrieved_count, question_count, output, framing, window, encoder.name
    )


@dataclass(frozen=True, slots=True)
class HistoryTrimmer:
    model: str
    window: int | None

    def trim(
        self, *, system: str, history: Sequence[Message], retrieved: Sequence[str], question: str, output: int
    ) -> tuple[list[Message], BudgetReport, bool]:
        remaining = list(history)
        while True:
            report = budget_report(
                self.model,
                window=self.window,
                system=system,
                history=remaining,
                retrieved=retrieved,
                question=question,
                output=output,
            )
            if report.remaining is None or report.remaining >= 0 or not remaining:
                return remaining, report, len(remaining) != len(history)
            # 删除最早一轮，避免保留失去对应问题的 assistant 消息。
            del remaining[0]
            while remaining and remaining[0].role == "assistant":
                del remaining[0]
