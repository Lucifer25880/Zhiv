"""查询及持久化设备记录。"""

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from zhivai.db.models import Device


class DeviceRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get(self, device_id: int, *, for_update: bool = False) -> Device | None:
        query = select(Device).where(Device.id == device_id, Device.deleted_at.is_(None))
        if for_update:
            query = query.with_for_update()
        return (await self.session.scalars(query)).one_or_none()

    async def get_by_code(self, code: str) -> Device | None:
        query = select(Device).where(Device.code == code, Device.deleted_at.is_(None))
        return (await self.session.scalars(query)).one_or_none()

    async def page(
        self,
        *,
        limit: int,
        cursor: int | None,
        q: str | None,
        workshop: str | None,
        external_only: bool = False,
    ) -> list[Device]:
        query = select(Device).where(Device.deleted_at.is_(None))
        if external_only:
            query = query.where(Device.source == "external")
        if cursor is not None:
            query = query.where(Device.id > cursor)
        if q is not None:
            query = query.where(
                or_(Device.code.contains(q, autoescape=True), Device.name.contains(q, autoescape=True))
            )
        if workshop is not None:
            query = query.where(Device.workshop == workshop)
        return list((await self.session.scalars(query.order_by(Device.id).limit(limit + 1))).all())

    async def count_by_source_status(
        self, workshop: str | None, *, external_only: bool = False
    ) -> dict[str, dict[str, int]]:
        query = select(Device.source, Device.status, func.count()).where(Device.deleted_at.is_(None))
        if external_only:
            query = query.where(Device.source == "external")
        if workshop is not None:
            query = query.where(Device.workshop == workshop)
        counts: dict[str, dict[str, int]] = {}
        for source, status, count in await self.session.execute(query.group_by(Device.source, Device.status)):
            bucket = counts.setdefault(source, {"online": 0, "offline": 0, "unknown": 0})
            bucket[status] = count
        return counts

    async def add(self, device: Device) -> None:
        self.session.add(device)
        await self.session.flush()
        await self.session.refresh(device)
