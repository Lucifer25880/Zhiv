"""设备详情的 Redis 旁路缓存。"""

import asyncio
import logging

from pydantic import ValidationError
from redis.asyncio import Redis
from redis.exceptions import RedisError

from zhivai.schemas.device import DeviceRead

logger = logging.getLogger(__name__)


class DeviceCache:
    def __init__(self, redis: Redis | None, *, ttl: int) -> None:
        self.redis = redis
        self.ttl = ttl
        self._locks = tuple(asyncio.Lock() for _ in range(64))

    def lock(self, device_id: int) -> asyncio.Lock:
        return self._locks[device_id % len(self._locks)]

    @staticmethod
    def key(device_id: int) -> str:
        return f"zhivai:device:v1:{device_id}"

    async def get(self, device_id: int) -> DeviceRead | None:
        if self.redis is not None:
            try:
                value = await self.redis.get(self.key(device_id))
                if value is not None:
                    return DeviceRead.model_validate_json(value)
            except (RedisError, ValidationError):
                logger.warning("设备详情缓存读取失败，回源数据库")
        return None

    async def set(self, device: DeviceRead) -> None:
        if self.redis is not None:
            try:
                await self.redis.set(
                    self.key(device.id), device.model_dump_json(exclude={"display_name"}), ex=self.ttl
                )
            except RedisError:
                logger.warning("设备详情缓存写入失败")

    async def invalidate(self, device_id: int) -> None:
        if self.redis is not None:
            try:
                await self.redis.delete(self.key(device_id))
            except RedisError:
                logger.warning("设备详情缓存失效失败，旧值将按 TTL 过期")
