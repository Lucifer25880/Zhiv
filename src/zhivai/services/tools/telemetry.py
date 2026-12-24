"""Query real historical or simulated sensor data and control simulations."""

from collections.abc import Awaitable, Callable
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from zhivai.core.exceptions import PermissionDenied
from zhivai.schemas.device import DeviceCode, DeviceUpdate
from zhivai.services.device_cache import DeviceCache
from zhivai.services.device_service import DeviceService
from zhivai.services.telemetry import read_telemetry
from zhivai.services.tools.registry import ToolSpec, bind_tool


class TelemetryArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    device_code: DeviceCode
    hours: int = Field(default=6, ge=1, le=24)
    end: datetime | None = None
    elapsed_hour: int | None = Field(default=None, ge=0, le=10000000)


class SimulationArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    device_code: DeviceCode
    action: Literal["start", "stop"]


def telemetry_tool(factory: async_sessionmaker[AsyncSession], cache: DeviceCache) -> ToolSpec:
    async def get_data(args: TelemetryArgs) -> dict[str, object]:
        async with factory() as session:
            device = await DeviceService(session, cache).get_by_code(args.device_code)
            return await read_telemetry(session, device, args.hours, args.end, args.elapsed_hour)

    return bind_tool(
        "get_device_telemetry",
        "查询设备传感器数据与来源。历史数据默认查询末尾6小时，可指定结束时间或UConn相对小时；模拟设备返回当前读数。",
        TelemetryArgs,
        get_data,
    )


def simulation_tool(
    factory: async_sessionmaker[AsyncSession],
    cache: DeviceCache,
    authorize_write: Callable[[], Awaitable[None]],
) -> ToolSpec:
    async def control(args: SimulationArgs) -> dict[str, object]:
        await authorize_write()
        async with factory() as session:
            service = DeviceService(session, cache)
            device = await service.get_by_code(args.device_code)
            if device.source != "simulated":
                raise PermissionDenied("只能启停模拟设备")
            await session.rollback()
            device = await service.update(
                device.id, DeviceUpdate(status="online" if args.action == "start" else "offline")
            )
        return {
            "device_code": device.code,
            "source": device.source,
            "status": device.status.value,
            "action": args.action,
            "note": "模拟设备控制成功",
        }

    return bind_tool(
        "control_simulated_device",
        "仅在用户明确要求启动或停止指定模拟设备时执行。真实历史数据设备不可控制。",
        SimulationArgs,
        control,
    )
