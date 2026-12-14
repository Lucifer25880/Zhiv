"""为幂等操作提供有界重试。"""

import asyncio
import logging
from collections.abc import Awaitable, Callable, Coroutine, Iterator
from functools import wraps
from math import isfinite
from random import uniform
from time import sleep

logger = logging.getLogger(__name__)


class RetryableError(Exception):
    """调用方判定为短暂故障的异常。"""


def _validate_backoff(attempts: int, base_delay: float, max_delay: float) -> None:
    if attempts < 1:
        raise ValueError("attempts 必须至少为 1")
    if not all(isfinite(delay) and delay >= 0 for delay in (base_delay, max_delay)):
        raise ValueError("退避时间必须是有限的非负数")


def _retry_delays(attempts: int, base_delay: float, max_delay: float) -> Iterator[float]:
    delay = min(base_delay, max_delay)
    for _ in range(attempts - 1):
        yield uniform(delay * 0.5, min(delay * 1.5, max_delay))  # noqa: S311
        delay = min(delay * 2, max_delay)


def retry[**P, R](
    *, attempts: int = 3, base_delay: float = 0.2, max_delay: float = 2.0
) -> Callable[[Callable[P, R]], Callable[P, R]]:
    """重试同步幂等调用中的短暂故障或连接错误。"""
    _validate_backoff(attempts, base_delay, max_delay)

    def decorate(func: Callable[P, R]) -> Callable[P, R]:
        name = getattr(func, "__qualname__", type(func).__qualname__)

        @wraps(func)
        def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
            for delay in _retry_delays(attempts, base_delay, max_delay):
                try:
                    return func(*args, **kwargs)
                except (RetryableError, ConnectionError):
                    logger.warning("%s 失败，%.2fs 后重试", name, delay)
                    sleep(delay)
            return func(*args, **kwargs)

        return wrapper

    return decorate


def async_retry[**P, R](
    *, attempts: int = 3, base_delay: float = 0.2, max_delay: float = 2.0, budget: float | None = None
) -> Callable[[Callable[P, Awaitable[R]]], Callable[P, Coroutine[object, object, R]]]:
    """重试异步幂等调用中的 RetryableError，可限制包含等待在内的总耗时。"""
    _validate_backoff(attempts, base_delay, max_delay)
    if budget is not None and (not isfinite(budget) or budget <= 0):
        raise ValueError("budget 必须是有限的正数")

    def decorate(func: Callable[P, Awaitable[R]]) -> Callable[P, Coroutine[object, object, R]]:
        name = getattr(func, "__qualname__", type(func).__qualname__)

        @wraps(func)
        async def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
            clock = asyncio.get_running_loop().time
            deadline = None if budget is None else clock() + budget
            timeout = asyncio.timeout_at(deadline)
            last_error: RetryableError | None = None
            try:
                async with timeout:
                    for delay in _retry_delays(attempts, base_delay, max_delay):
                        try:
                            return await func(*args, **kwargs)
                        except RetryableError as exc:
                            if deadline is not None and clock() + delay >= deadline:
                                raise
                            last_error = exc
                            logger.warning("%s 失败，%.2fs 后重试", name, delay)
                            await asyncio.sleep(delay)
                    return await func(*args, **kwargs)
            except TimeoutError:
                if timeout.expired() and last_error is not None:
                    raise last_error from None
                raise

        return wrapper

    return decorate
