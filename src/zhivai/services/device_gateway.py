"""HTTP adapter for an external equipment API."""

import asyncio
from typing import Any

import httpx
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from zhivai.core.exceptions import ServiceUnavailable
from zhivai.db.models import Device
from zhivai.domain.device import DeviceStatus
from zhivai.schemas.device import DeviceCode, DeviceName, Workshop


class RemoteDevice(BaseModel):
    code: DeviceCode
    name: DeviceName
    workshop: Workshop
    status: DeviceStatus


class RemoteParameters(BaseModel):
    target: float
    load_pct: float


class RemoteDeviceState(RemoteDevice):
    type: str
    condition: str
    fault: str | None
    updated_at: str
    runtime_seconds: int
    cycles: int
    parameters: RemoteParameters
    target_label: str
    target_unit: str
    target_min: float
    target_max: float
    metrics: dict[str, float]


class RemoteAlarm(BaseModel):
    fault: str
    acknowledged: bool


class RemoteMetric(BaseModel):
    mean: float
    min: float
    max: float


class RemoteSample(BaseModel):
    observed_at: str
    samples: int
    metrics: dict[str, RemoteMetric]


class RemoteTelemetry(BaseModel):
    points: list[RemoteSample]


class DeviceGateway:
    def __init__(
        self,
        base_url: str,
        factory: async_sessionmaker[AsyncSession],
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.factory = factory
        self.client = client or httpx.AsyncClient(base_url=self.base_url, timeout=3, trust_env=False)
        self.lock = asyncio.Lock()

    async def close(self) -> None:
        await self.client.aclose()

    async def request(self, method: str, path: str, payload: dict[str, object] | None = None) -> Any:
        try:
            response = await self.client.request(method, "/api/v1" + path, json=payload)
            response.raise_for_status()
            return response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise ServiceUnavailable("外部设备接口不可用或拒绝请求") from exc

    async def sync(self) -> bool:
        async with self.lock:
            connected = True
            try:
                remote = [RemoteDevice.model_validate(item) for item in await self.request("GET", "/devices")]
            except (ServiceUnavailable, ValueError, TypeError):
                remote = []
                connected = False
            async with self.factory.begin() as session:
                rows = (await session.scalars(select(Device))).all()
                existing = {row.code: row for row in rows}
                seen = set()
                for item in remote:
                    seen.add(item.code)
                    row = existing.get(item.code)
                    if row is None:
                        session.add(
                            Device(
                                code=item.code,
                                name=item.name,
                                workshop=item.workshop,
                                status=item.status,
                                source="external",
                                source_ref=self.base_url,
                            )
                        )
                    elif row.source == "external" and row.deleted_at is None:
                        row.status = item.status
                        row.name = item.name
                        row.workshop = item.workshop
                        row.source_ref = self.base_url
                for row in rows:
                    if row.source == "external" and row.code not in seen and row.deleted_at is None:
                        row.status = DeviceStatus.UNKNOWN
            return connected

    async def telemetry(self, code: str, limit: int = 60) -> dict[str, object]:
        data = await self.request("GET", f"/devices/{code}/telemetry?limit={limit}")
        try:
            return RemoteTelemetry.model_validate(data).model_dump(mode="json")
        except ValueError as exc:
            raise ServiceUnavailable("设备监测返回格式无效") from exc

    async def state(self, code: str) -> dict[str, object]:
        data = await self.request("GET", f"/devices/{code}/status")
        return RemoteDeviceState.model_validate(data).model_dump(mode="json")

    async def alarms(self, code: str) -> list[dict[str, object]]:
        data = await self.request("GET", f"/devices/{code}/alarms")
        return [RemoteAlarm.model_validate(item).model_dump(mode="json") for item in data]

    async def configure(self, code: str, target: float, load_pct: float) -> dict[str, object]:
        data = await self.request(
            "PUT", f"/devices/{code}/parameters", {"target": target, "load_pct": load_pct}
        )
        return RemoteDeviceState.model_validate(data).model_dump(mode="json")

    async def command(self, code: str, action: str) -> dict[str, object]:
        data = await self.request("POST", f"/devices/{code}/commands/{action}")
        return RemoteDevice.model_validate(data).model_dump(mode="json")
