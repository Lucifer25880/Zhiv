"""Translate the native Messages API into ZhivAI tool turns."""

import json
from collections.abc import Callable, Sequence
from typing import Any, Literal

import httpx

from zhivai.llm.contracts import Message, Usage
from zhivai.llm.provider_errors import ProviderError
from zhivai.llm.tool_contracts import ToolCall, ToolDefinition, ToolMessage, ToolResultMessage, ToolTurn


def _payload(messages: Sequence[ToolMessage]) -> tuple[str, list[dict[str, Any]]]:
    system: list[str] = []
    conversation: list[dict[str, Any]] = []

    def append(role: str, blocks: list[dict[str, Any]]) -> None:
        if conversation and conversation[-1]["role"] == role:
            conversation[-1]["content"].extend(blocks)
        else:
            conversation.append({"role": role, "content": blocks})

    for message in messages:
        if isinstance(message, Message):
            if message.role == "system":
                system.append(message.content)
            else:
                append(message.role, [{"type": "text", "text": message.content}])
        elif isinstance(message, ToolTurn):
            blocks: list[dict[str, Any]] = []
            if message.text:
                blocks.append({"type": "text", "text": message.text})
            blocks.extend(
                {"type": "tool_use", "id": call.id, "name": call.name, "input": json.loads(call.arguments)}
                for call in message.calls
            )
            append("assistant", blocks)
        elif isinstance(message, ToolResultMessage):
            append(
                "user", [{"type": "tool_result", "tool_use_id": message.call_id, "content": message.content}]
            )
    return "\n\n".join(system), conversation


def _usage(data: dict[str, Any]) -> Usage | None:
    if not data:
        return None
    cached = data.get("cache_read_input_tokens", 0)
    return Usage(
        data.get("input_tokens", 0) + cached + data.get("cache_creation_input_tokens", 0),
        data.get("output_tokens", 0),
        cached,
    )


def _turn(blocks: list[dict[str, Any]], reason: str | None, usage: dict[str, Any]) -> ToolTurn:
    text = "".join(block["text"] for block in blocks if block["type"] == "text")
    calls = tuple(
        ToolCall(block["id"], block["name"], json.dumps(block["input"], ensure_ascii=False))
        for block in blocks
        if block["type"] == "tool_use"
    )
    mapped = {
        "end_turn": "stop",
        "stop_sequence": "stop",
        "tool_use": "tool_calls",
        "max_tokens": "length",
    }.get(reason or "", reason)
    return ToolTurn(text, calls, mapped, _usage(usage))


class AnthropicToolProvider:
    def __init__(
        self, client: httpx.AsyncClient, model: str, on_delta: Callable[[str], None] | None = None
    ) -> None:
        self.client = client
        self.model = model
        self.on_delta = on_delta

    async def turn(
        self,
        messages: Sequence[ToolMessage],
        tools: Sequence[ToolDefinition],
        *,
        choice: Literal["auto", "none"],
        max_tokens: int,
        stream: bool = False,
    ) -> ToolTurn:
        system, conversation = _payload(messages)
        payload: dict[str, Any] = {
            "model": self.model,
            "system": system,
            "messages": conversation,
            "max_tokens": max_tokens,
            "stream": stream,
        }
        if tools:
            payload["tools"] = [
                {"name": tool.name, "description": tool.description, "input_schema": tool.parameters}
                for tool in tools
            ]
            payload["tool_choice"] = {"type": choice}
        if not stream:
            response = await self.client.post("messages", json=payload)
            response.raise_for_status()
            data = response.json()
            return _turn(data["content"], data.get("stop_reason"), data.get("usage", {}))

        blocks: dict[int, dict[str, Any]] = {}
        arguments: dict[int, str] = {}
        usage: dict[str, Any] = {}
        reason = None
        stopped = False
        async with self.client.stream("POST", "messages", json=payload) as response:
            if response.is_error:
                await response.aread()
                response.raise_for_status()
            async for line in response.aiter_lines():
                if not line.startswith("data:"):
                    continue
                event = json.loads(line[5:])
                kind = event["type"]
                if kind == "message_start":
                    usage.update(event["message"].get("usage", {}))
                elif kind == "content_block_start":
                    index = event["index"]
                    block = event["content_block"]
                    blocks[index] = block
                    if block["type"] == "text" and block.get("text") and self.on_delta:
                        self.on_delta(block["text"])
                elif kind == "content_block_delta":
                    index, delta = event["index"], event["delta"]
                    if delta["type"] == "text_delta":
                        blocks[index]["text"] += delta["text"]
                        if self.on_delta:
                            self.on_delta(delta["text"])
                    elif delta["type"] == "input_json_delta":
                        arguments[index] = arguments.get(index, "") + delta["partial_json"]
                elif kind == "message_delta":
                    usage.update(event.get("usage", {}))
                    reason = event["delta"].get("stop_reason") or reason
                elif kind == "message_stop":
                    stopped = True
                    break
                elif kind == "error":
                    overloaded = event.get("error", {}).get("type") == "overloaded_error"
                    raise ProviderError("overloaded" if overloaded else "server", retryable=overloaded)
        if not stopped or reason is None or reason == "max_tokens":
            raise ProviderError("invalid_response")
        for index, raw in arguments.items():
            blocks[index]["input"] = json.loads(raw)
        return _turn([blocks[index] for index in sorted(blocks)], reason, usage)
