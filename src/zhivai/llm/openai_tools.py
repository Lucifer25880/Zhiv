"""OpenAI-compatible Function Calling adapter, including streamed fragments."""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Literal

from openai import AsyncOpenAI, omit
from openai.types.chat import ChatCompletionMessageParam, ChatCompletionToolParam

from zhivai.llm.contracts import Message, Usage
from zhivai.llm.tool_contracts import ToolCall, ToolDefinition, ToolMessage, ToolResultMessage, ToolTurn


def _messages(messages: Sequence[ToolMessage]) -> list[ChatCompletionMessageParam]:
    result: list[ChatCompletionMessageParam] = []
    for message in messages:
        if isinstance(message, ToolResultMessage):
            result.append({"role": "tool", "tool_call_id": message.call_id, "content": message.content})
        elif isinstance(message, ToolTurn):
            result.append(
                {
                    "role": "assistant",
                    "content": message.text or None,
                    "tool_calls": [
                        {
                            "id": call.id,
                            "type": "function",
                            "function": {"name": call.name, "arguments": call.arguments},
                        }
                        for call in message.calls
                    ],
                }
            )
        elif isinstance(message, Message):
            if message.role == "system":
                result.append({"role": "system", "content": message.content})
            elif message.role == "user":
                result.append({"role": "user", "content": message.content})
            else:
                result.append({"role": "assistant", "content": message.content})
    return result


@dataclass(slots=True)
class _Fragment:
    id: str = ""
    name: str = ""
    arguments: str = ""


class OpenAIToolProvider:
    def __init__(
        self,
        client: AsyncOpenAI,
        model: str,
        on_delta: Callable[[str], None] | None = None,
        extra_body: dict[str, object] | None = None,
    ) -> None:
        self.client = client
        self.model = model
        self.on_delta = on_delta
        self.extra_body = extra_body

    async def turn(
        self,
        messages: Sequence[ToolMessage],
        tools: Sequence[ToolDefinition],
        *,
        choice: Literal["auto", "none"],
        max_tokens: int,
        stream: bool = False,
    ) -> ToolTurn:
        schemas: list[ChatCompletionToolParam] = [
            {
                "type": "function",
                "function": {
                    "name": tool.name,
                    "description": tool.description,
                    "parameters": tool.parameters,
                },
            }
            for tool in tools
        ]
        if not stream:
            response = await self.client.chat.completions.create(
                model=self.model,
                messages=_messages(messages),
                tools=schemas or omit,
                tool_choice=choice if schemas else omit,
                max_tokens=max_tokens,
                n=1,
                extra_body=self.extra_body,
            )
            if not response.choices:
                raise ValueError("模型响应缺少候选")
            selection = response.choices[0]
            calls = []
            for call in selection.message.tool_calls or []:
                if call.type != "function":
                    raise ValueError("不支持的工具类型")
                calls.append(ToolCall(call.id, call.function.name, call.function.arguments))
            response_usage = response.usage
            cached = (
                response_usage.prompt_tokens_details.cached_tokens
                if response_usage and response_usage.prompt_tokens_details
                else None
            )
            return ToolTurn(
                selection.message.content or "",
                tuple(calls),
                selection.finish_reason,
                Usage(response_usage.prompt_tokens, response_usage.completion_tokens, cached or 0)
                if response_usage
                else None,
            )

        response_stream = await self.client.chat.completions.create(
            model=self.model,
            messages=_messages(messages),
            tools=schemas or omit,
            tool_choice=choice if schemas else omit,
            max_tokens=max_tokens,
            n=1,
            stream=True,
            stream_options={"include_usage": True},
            extra_body=self.extra_body,
        )
        parts: list[str] = []
        fragments: dict[int, _Fragment] = {}
        finish_reason: str | None = None
        usage: Usage | None = None
        async with response_stream:
            async for chunk in response_stream:
                if chunk.usage is not None:
                    cached = (
                        chunk.usage.prompt_tokens_details.cached_tokens
                        if chunk.usage.prompt_tokens_details
                        else None
                    )
                    usage = Usage(chunk.usage.prompt_tokens, chunk.usage.completion_tokens, cached or 0)
                if not chunk.choices:
                    continue
                selection_delta = chunk.choices[0]
                delta = selection_delta.delta
                if delta.content:
                    parts.append(delta.content)
                    if self.on_delta is not None:
                        self.on_delta(delta.content)
                finish_reason = selection_delta.finish_reason or finish_reason
                for call_delta in delta.tool_calls or []:
                    slot = fragments.setdefault(call_delta.index, _Fragment())
                    slot.id += call_delta.id or ""
                    if call_delta.function:
                        slot.name += call_delta.function.name or ""
                        slot.arguments += call_delta.function.arguments or ""
        if finish_reason is None or finish_reason == "length":
            raise ValueError("模型流式响应未完整结束")
        return ToolTurn(
            "".join(parts),
            tuple(ToolCall(slot.id, slot.name, slot.arguments) for _, slot in sorted(fragments.items())),
            finish_reason,
            usage,
        )
