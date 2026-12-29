"""Schema-first model responses with bounded local validation repairs."""

import json
import logging
from collections.abc import Callable
from typing import Any, Literal

from openai import AsyncOpenAI, BadRequestError, omit
from openai.types.chat import ChatCompletionMessageParam
from openai.types.shared_params import ResponseFormatJSONObject, ResponseFormatJSONSchema
from pydantic import BaseModel, ValidationError

from zhivai.llm.contracts import Message
from zhivai.llm.tool_contracts import ToolProvider

logger = logging.getLogger(__name__)
_BUSINESS_KEYS = {
    "title",
    "default",
    "pattern",
    "minLength",
    "maxLength",
    "minimum",
    "maximum",
    "exclusiveMinimum",
    "exclusiveMaximum",
    "minItems",
    "maxItems",
    "format",
}


class StructuredOutputError(ValueError):
    """Model response could not be validated."""


def to_strict_schema(model: type[BaseModel]) -> dict[str, Any]:
    def normalize(node: dict[str, Any]) -> None:
        for key in _BUSINESS_KEYS:
            node.pop(key, None)
        properties = node.get("properties")
        if properties is not None:
            node["additionalProperties"] = False
            node["required"] = list(properties)
        for group in ("properties", "$defs"):
            for child in node.get(group, {}).values():
                normalize(child)
        for alternative in ("anyOf", "oneOf", "allOf"):
            for child in node.get(alternative, []):
                normalize(child)
        if isinstance(node.get("items"), dict):
            normalize(node["items"])

    schema = model.model_json_schema()
    normalize(schema)
    return schema


def _unsupported_format(exc: BadRequestError, mode: str) -> bool:
    message = exc.message.lower()
    return (exc.param == "response_format" or mode in message or "response_format" in message) and any(
        term in message for term in ("not support", "unsupported", "unknown format", "不支持")
    )


async def extract_structured[T: BaseModel](
    client: AsyncOpenAI | None,
    model: str,
    schema_model: type[T],
    *,
    prompt: str,
    data: str,
    check: Callable[[T], None],
    provider: ToolProvider | None = None,
) -> tuple[T, Literal["json_schema", "json_object", "prompt"]]:
    schema = to_strict_schema(schema_model)
    messages: list[ChatCompletionMessageParam] = [
        {
            "role": "system",
            "content": prompt + "\n只返回 JSON。字段契约：" + json.dumps(schema, ensure_ascii=False),
        },
        {"role": "user", "content": data},
    ]
    strict: ResponseFormatJSONSchema = {
        "type": "json_schema",
        "json_schema": {"name": schema_model.__name__, "strict": True, "schema": schema},
    }
    json_mode: ResponseFormatJSONObject = {"type": "json_object"}
    mode: Literal["json_schema", "json_object", "prompt"] = "prompt" if provider else "json_schema"
    repairs = 0
    while True:
        if provider is not None:
            turn = await provider.turn(
                [
                    Message(message["role"], str(message["content"]))
                    for message in messages
                    if message["role"] in ("system", "user", "assistant")
                ],
                [],
                choice="none",
                max_tokens=1024,
            )
            if turn.finish_reason != "stop":
                raise StructuredOutputError("incomplete")
            raw = turn.text
        else:
            assert client is not None
            try:
                response = await client.chat.completions.create(
                    model=model,
                    messages=messages,
                    max_tokens=1024,
                    temperature=0,
                    response_format=strict
                    if mode == "json_schema"
                    else json_mode
                    if mode == "json_object"
                    else omit,
                    extra_body={"enable_thinking": False} if model.startswith("qwen") else None,
                )
            except BadRequestError as exc:
                if mode == "prompt" or not _unsupported_format(exc, mode):
                    raise
                logger.info("structured_output model=%s mode=%s error_type=unsupported_format", model, mode)
                mode = "json_object" if mode == "json_schema" else "prompt"
                continue
            if not response.choices:
                raise StructuredOutputError("empty_response")
            choice = response.choices[0]
            if choice.finish_reason != "stop" or choice.message.refusal:
                raise StructuredOutputError("truncated" if choice.finish_reason == "length" else "incomplete")
            raw = choice.message.content or ""
        try:
            result = schema_model.model_validate_json(raw)
            check(result)
            return result, mode
        except ValidationError as exc:
            errors = exc.errors(include_url=False, include_input=False, include_context=False)
            details = [
                {"path": list(item["loc"]), "type": item["type"], "message": item["msg"]} for item in errors
            ]
            error_type = "syntax" if any(item["type"] == "json_invalid" for item in errors) else "validation"
        except ValueError as exc:
            details = [{"path": [], "message": str(exc)}]
            error_type = "semantic"
        logger.info(
            "structured_output model=%s mode=%s attempt=%d error_type=%s",
            model,
            mode,
            repairs + 1,
            error_type,
        )
        if repairs >= 2:
            raise StructuredOutputError(error_type)
        repairs += 1
        messages = [
            *messages[:2],
            {"role": "assistant", "content": raw},
            {
                "role": "user",
                "content": "校验错误：" + json.dumps(details, ensure_ascii=False) + "。修正后返回完整 JSON。",
            },
        ]
