"""受限工具循环及工具执行摘要。"""

import asyncio
from collections.abc import Callable

from pydantic import BaseModel

from zhivai.llm.contracts import Message
from zhivai.llm.prompts import system_prompt
from zhivai.llm.tool_contracts import ToolCall, ToolMessage, ToolProvider, ToolResultMessage, ToolTurn
from zhivai.security.policies import WRITE_TOOLS
from zhivai.services.tools.registry import ToolExecution, ToolRegistry


class ChatResult(BaseModel):
    answer: str
    tool_calls: list[ToolExecution]
    step_limit_reached: bool
    metrics: dict[str, object] | None = None


ChatEventSink = Callable[[str, dict[str, object]], None]


def _validate_calls(turn: ToolTurn, seen: set[str]) -> None:
    ids = [call.id for call in turn.calls]
    if (
        turn.finish_reason != "tool_calls"
        or not all(ids)
        or len(set(ids)) != len(ids)
        or seen.intersection(ids)
    ):
        raise ValueError("模型工具调用 ID 或结束状态无效")
    seen.update(ids)


async def chat_with_tools(
    provider: ToolProvider,
    registry: ToolRegistry,
    question: str,
    *,
    max_steps: int = 3,
    max_calls_per_step: int = 8,
    max_tokens: int = 1024,
    stream: bool = False,
    gateway_mode: bool = False,
    on_event: ChatEventSink | None = None,
) -> ChatResult:
    if max_steps < 0 or max_calls_per_step < 1 or max_tokens < 1 or not question.strip():
        raise ValueError("聊天步数、工具数、输出预算或输入无效")
    messages: list[ToolMessage] = [
        Message("system", system_prompt("tool_chat", 10 if gateway_mode else 11)),
        Message("user", question),
    ]
    executions: list[ToolExecution] = []
    seen: set[str] = set()

    async def execute(index: int, call: ToolCall) -> tuple[ToolResultMessage, ToolExecution]:
        result, summary = await registry.run(call, allowed=index < max_calls_per_step)
        if on_event is not None:
            on_event("tool_result", summary.model_dump(mode="json"))
        return result, summary

    for _ in range(max_steps):
        turn = await provider.turn(
            messages, registry.definitions, choice="auto", max_tokens=max_tokens, stream=stream
        )
        if not turn.calls:
            if turn.finish_reason == "tool_calls":
                raise ValueError("模型响应缺少工具调用")
            return ChatResult(answer=turn.text, tool_calls=executions, step_limit_reached=False)
        _validate_calls(turn, seen)
        if on_event is not None:
            on_event("reset", {})
            on_event("tool_start", {"tools": [call.name for call in turn.calls[:max_calls_per_step]]})
        messages.append(turn)
        # Examine read results before allowing a write proposal in the same model turn.
        reads = [(index, call) for index, call in enumerate(turn.calls) if call.name not in WRITE_TOOLS]
        writes = [(index, call) for index, call in enumerate(turn.calls) if call.name in WRITE_TOOLS]
        results = dict(
            zip(
                (index for index, _ in reads),
                await asyncio.gather(*(execute(index, call) for index, call in reads)),
                strict=True,
            )
        )
        for index, call in writes:
            results[index] = await execute(index, call)
        for result, summary in (results[index] for index in range(len(turn.calls))):
            messages.append(result)
            executions.append(summary)
        if any(summary.approval is not None for summary in executions):
            return ChatResult(
                answer="已准备设备操作请求，请核对设备编号和操作参数后确认执行。",
                tool_calls=executions,
                step_limit_reached=False,
            )
    # 工具额度耗尽后仅允许生成最终答复；拒绝执行兜底返回的新调用。
    final = await provider.turn(
        messages, registry.definitions, choice="none", max_tokens=max_tokens, stream=stream
    )
    if final.calls or final.finish_reason == "tool_calls":
        raise ValueError("模型未遵守工具禁用要求")
    return ChatResult(answer=final.text, tool_calls=executions, step_limit_reached=True)
