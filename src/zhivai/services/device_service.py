"""设备业务规则与写入事务。"""

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from zhivai.core.exceptions import DeviceCodeDuplicated, DeviceNotFound, PermissionDenied
from zhivai.db.models import Device, utc_time
from zhivai.repositories.device import DeviceRepository
from zhivai.schemas.device import DeviceCreate, DeviceListOut, DeviceRead, DeviceUpdate
from zhivai.services.device_cache import DeviceCache
from zhivai.services.device_gateway import DeviceGateway


class DeviceService:
    def __init__(
        self, session: AsyncSession, cache: DeviceCache, gateway: DeviceGateway | None = None
    ) -> None:
        self.session = session
        self.repo = DeviceRepository(session)
        self.cache = cache
        self.gateway = gateway

    async def list(
        self, *, limit: int, cursor: int | None, q: str | None, workshop: str | None
    ) -> DeviceListOut:
        if self.gateway:
            await self.gateway.sync()
        rows = await self.repo.page(
            limit=limit, cursor=cursor, q=q, workshop=workshop, external_only=self.gateway is not None
        )
        return DeviceListOut(
            items=[DeviceRead.model_validate(row) for row in rows[:limit]],
            next_cursor=rows[limit - 1].id if len(rows) > limit else None,
            total=await self.repo.count(q=q, workshop=workshop, external_only=self.gateway is not None),
        )

    async def _require(self, device_id: int, *, for_update: bool = False) -> Device:
        device = await self.repo.get(device_id, for_update=for_update)
        if device is None:
            raise DeviceNotFound()
        return device

    async def get(self, device_id: int) -> DeviceRead:
        if self.gateway:
            await self.gateway.sync()
        cached = await self.cache.get(device_id)
        if cached is not None and cached.source != "external":
            return cached
        async with self.cache.lock(device_id):
            cached = await self.cache.get(device_id)
            if cached is not None and cached.source != "external":
                return cached
            device = DeviceRead.model_validate(await self._require(device_id))
            if device.source != "external":
                await self.cache.set(device)
            return device

    async def get_by_code(self, code: str) -> DeviceRead:
        if self.gateway:
            await self.gateway.sync()
        device = await self.repo.get_by_code(code)
        if device is None or (self.gateway is not None and device.source in {"manual", "simulated"}):
            raise DeviceNotFound()
        return DeviceRead.model_validate(device)

    async def create(self, payload: DeviceCreate) -> DeviceRead:
        if self.gateway is not None:
            raise PermissionDenied("请通过设备网关注册设备")
        device = Device(
            code=payload.code,
            name=payload.name,
            workshop=payload.workshop,
            status=payload.status,
            source=payload.source,
        )
        try:
            async with self.session.begin():
                await self.repo.add(device)
                result = DeviceRead.model_validate(device)
        except IntegrityError as exc:
            # 只转换设备编号对应的唯一约束错误。
            message = str(exc.orig)
            if "uq_device_code" in message or "UNIQUE constraint failed: device.code" in message:
                raise DeviceCodeDuplicated() from exc
            raise
        return result

    async def update(self, device_id: int, payload: DeviceUpdate) -> DeviceRead:
        async with self.cache.lock(device_id):
            async with self.session.begin():
                device = await self._require(device_id, for_update=True)
                if device.source == "external":
                    raise PermissionDenied("外部设备资料由设备网关管理")
                if payload.name is not None:
                    device.name = payload.name
                if payload.workshop is not None:
                    device.workshop = payload.workshop
                if payload.status is not None:
                    if device.source in {"metropt", "uconn"} and payload.status != device.status:
                        raise PermissionDenied("历史监测设备没有实时控制接口")
                    device.status = payload.status
                await self.session.flush()
                await self.session.refresh(device)
                result = DeviceRead.model_validate(device)
            await self.cache.invalidate(device_id)
        return result

    async def delete(self, device_id: int) -> None:
        async with self.cache.lock(device_id):
            async with self.session.begin():
                device = await self._require(device_id, for_update=True)
                device.deleted_at = utc_time()
            await self.cache.invalidate(device_id)
