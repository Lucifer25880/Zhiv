"""为同步和异步调用记录耗时。"""

import logging
from collections.abc import Callable, Coroutine
from functools import wraps
from time import perf_counter

logger = logging.getLogger(__name__)


def timed[**P, R](func: Callable[P, R]) -> Callable[P, R]:
    name = getattr(func, "__qualname__", type(func).__qualname__)

    @wraps(func)
    def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
        start = perf_counter()
        try:
            return func(*args, **kwargs)
        finally:
            logger.debug("%s 耗时 %.4fs", name, perf_counter() - start)

    return wrapper


def async_timed[**P, R](
    func: Callable[P, Coroutine[object, object, R]],
) -> Callable[P, Coroutine[object, object, R]]:
    name = getattr(func, "__qualname__", type(func).__qualname__)

    @wraps(func)
    async def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
        start = perf_counter()
        try:
            return await func(*args, **kwargs)
        finally:
            logger.debug("%s 耗时 %.4fs", name, perf_counter() - start)

    return wrapper
