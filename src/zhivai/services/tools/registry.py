"""通过类装饰器按名称注册工具。"""

import asyncio
import json
import logging
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from time import perf_counter

from pydantic import BaseModel, ValidationError

from zhivai.core.exceptions import ZhivError
from zhivai.llm.tool_contracts import ToolCall, ToolDefinition, ToolResultMessage

logger = logging.getLogger(__name__)

TOOLS: dict[str, type[object]] = {}


def register_tool[T](name: str) -> Callable[[type[T]], type[T]]:
    def decorate(cls: type[T]) -> type[T]:
        if name in TOOLS:
            raise ValueError(f"工具名已注册: {name}")
        TOOLS[name] = cls
        return cls

    return decorate


@dataclass(frozen=True, slots=True)
class ToolSpec:
    name: str
    description: str
    args_model: type[BaseModel]
    invoke: Callable[[BaseModel], Awaitable[dict[str, object]]]

    def definition(self) -> ToolDefinition:
        return ToolDefinition(self.name, self.description, self.args_model.model_json_schema())


def bind_tool[T: BaseModel](
    name: str, description: str, args_model: type[T], handler: Callable[[T], Awaitable[dict[str, object]]]
) -> ToolSpec:
    async def invoke(args: BaseModel) -> dict[str, object]:
        assert isinstance(args, args_model)
        return await handler(args)

    return ToolSpec(name, description, args_model, invoke)


class ToolExecution(BaseModel):
    call_id: str
    tool_name: str
    ok: bool
    error: str | None = None
    device_code: str | None = None
    elapsed_ms: float


class ToolRegistry:
    def __init__(self, specs: Sequence[ToolSpec], *, timeout: float = 10) -> None:
        self._specs = {spec.name: spec for spec in specs}
        if len(self._specs) != len(specs) or timeout <= 0:
            raise ValueError("工具名重复或超时配置无效")
        self.timeout = timeout

    @property
    def definitions(self) -> tuple[ToolDefinition, ...]:
        return tuple(spec.definition() for spec in self._specs.values())

    async def run(self, call: ToolCall, *, allowed: bool = True) -> tuple[ToolResultMessage, ToolExecution]:
        start = perf_counter()
        spec = self._specs.get(call.name)
        device_code: str | None = None
        payload: dict[str, object]
        error: str | None = None
        if not allowed:
            error = "tool_limit"
        elif spec is None:
            error = "unknown_tool"
        else:
            try:
                args = spec.args_model.model_validate_json(call.arguments)
            except ValidationError:
                error = "invalid_arguments"
            else:
                code = getattr(args, "device_code", None)
                device_code = code if isinstance(code, str) else None
                try:
                    async with asyncio.timeout(self.timeout):
                        data = await spec.invoke(args)
                    payload = {"ok": True, "data": data}
                    content = json.dumps(payload, ensure_ascii=False)
                except TimeoutError:
                    error = "tool_timeout"
                except ZhivError as exc:
                    error = exc.code
                except Exception as exc:
                    logger.warning("tool_name=%s failure_type=%s", spec.name, type(exc).__name__)
                    error = "tool_failed"
        if error is not None:
            messages = {
                "invalid_arguments": "请按工具参数 Schema 修正输入",
                "unknown_tool": "请选择已声明的工具名",
                "DEVICE_NOT_FOUND": "设备不存在，请核对完整设备编号",
                "DEPENDENCY_UNAVAILABLE": "数据服务当前不可用",
            }
            content = json.dumps(
                {"ok": False, "error": error, "message": messages.get(error, "工具未完成调用")},
                ensure_ascii=False,
            )
        elapsed = round((perf_counter() - start) * 1000, 2)
        summary = ToolExecution(
            call_id=call.id,
            tool_name=spec.name if spec else "unknown_tool",
            ok=error is None,
            error=error,
            device_code=device_code,
            elapsed_ms=elapsed,
        )
        logger.info(
            "tool_name=%s device_id=%s ok=%s elapsed_ms=%.2f",
            summary.tool_name,
            summary.device_code,
            summary.ok,
            elapsed,
        )
        return ToolResultMessage(call.id, content), summary
