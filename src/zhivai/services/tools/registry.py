"""通过类装饰器按名称注册工具。"""

from collections.abc import Callable

TOOLS: dict[str, type[object]] = {}


def register_tool[T](name: str) -> Callable[[type[T]], type[T]]:
    def decorate(cls: type[T]) -> type[T]:
        if name in TOOLS:
            raise ValueError(f"工具名已注册: {name}")
        TOOLS[name] = cls
        return cls

    return decorate
