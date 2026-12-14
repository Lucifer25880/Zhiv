"""Redis 滑动窗口写入限流。"""

from collections.abc import Awaitable
from typing import cast
from uuid import uuid4

from redis.asyncio import Redis

_SLIDING_WINDOW = """
local t = redis.call('TIME')
local now = t[1] * 1000 + math.floor(t[2] / 1000)
redis.call('ZREMRANGEBYSCORE', KEYS[1], '-inf', now - ARGV[1])
if redis.call('ZCARD', KEYS[1]) >= tonumber(ARGV[2]) then return 0 end
redis.call('ZADD', KEYS[1], now, ARGV[3])
redis.call('PEXPIRE', KEYS[1], ARGV[1])
return 1
"""


async def allow_device_write(redis: Redis, key: str, *, limit: int, window_ms: int = 60_000) -> bool:
    result = await cast(Awaitable[object], redis.eval(_SLIDING_WINDOW, 1, key, window_ms, limit, uuid4().hex))
    return result == 1
