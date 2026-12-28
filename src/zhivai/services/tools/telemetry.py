"""Query real historical or simulated sensor data and control simulations."""

import asyncio
from collections.abc import Awaitable, Callable
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from zhivai.core.exceptions import PermissionDenied
from zhivai.schemas.device import DeviceCode, DeviceUpdate
from zhivai.services.device_cache import DeviceCache
from zhivai.services.device_gateway import DeviceGateway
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


def telemetry_tool(
    factory: async_sessionmaker[AsyncSession], cache: DeviceCache, gateway: DeviceGateway | None = None
) -> ToolSpec:
    async def get_data(args: TelemetryArgs) -> dict[str, object]:
        async with factory() as session:
            device = await DeviceService(session, cache, gateway).get_by_code(args.device_code)
            data = await read_telemetry(
                session, device, args.hours, args.end, args.elapsed_hour, gateway=gateway
            )
            if device.source == "external" and isinstance(data["points"], list):
                data["points"] = data["points"][-12:]
            return data

    return bind_tool(
        "get_device_telemetry",
        "查询设备传感器数据与来源。历史数据默认查询末尾6小时；API接入设备返回近期采样，本地模拟设备返回当前读数。",
        TelemetryArgs,
        get_data,
    )


def simulation_tool(
    factory: async_sessionmaker[AsyncSession],
    cache: DeviceCache,
    authorize_write: Callable[[], Awaitable[None]],
    gateway: DeviceGateway | None = None,
) -> ToolSpec:
    async def control(args: SimulationArgs) -> dict[str, object]:
        await authorize_write()
        async with factory() as session:
            service = DeviceService(session, cache, gateway)
            device = await service.get_by_code(args.device_code)
            if device.source == "external" and gateway:
                await session.rollback()
                result = await gateway.command(device.code, args.action)
                await gateway.sync()
                return {
                    "device_code": device.code,
                    "source": "external",
                    "action": args.action,
                    **result,
                    "environment": "simulation",
                }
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
        "control_device",
        "按用户明确指令启动或停止指定可控设备，支持API接入和本地模拟设备，历史设备仅可查询。",
        SimulationArgs,
        control,
    )


class GatewayStateArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    device_code: DeviceCode


class GatewayConfigureArgs(GatewayStateArgs):
    target: float = Field(allow_inf_nan=False)
    load_pct: float = Field(ge=0, le=100, allow_inf_nan=False)


def gateway_state_tool(gateway: DeviceGateway) -> ToolSpec:
    async def inspect(args: GatewayStateArgs) -> dict[str, object]:
        async with gateway.factory() as session:
            device = await DeviceService(session, DeviceCache(None, ttl=30), gateway).get_by_code(
                args.device_code
            )
            if device.source != "external":
                raise PermissionDenied("仅支持独立设备网关")
        state, alarms = await asyncio.gather(
            gateway.request("GET", f"/devices/{args.device_code}/status"),
            gateway.request("GET", f"/devices/{args.device_code}/alarms"),
        )
        return {"device_code": args.device_code, "state": state, "alarms": alarms}

    return bind_tool(
        "get_gateway_device_state",
        "通过独立设备API查询参数、工况、能力范围和活动告警。",
        GatewayStateArgs,
        inspect,
    )


def gateway_configure_tool(
    gateway: DeviceGateway, authorize_write: Callable[[], Awaitable[None]]
) -> ToolSpec:
    async def configure(args: GatewayConfigureArgs) -> dict[str, object]:
        await authorize_write()
        async with gateway.factory() as session:
            device = await DeviceService(session, DeviceCache(None, ttl=30), gateway).get_by_code(
                args.device_code
            )
            if device.source != "external":
                raise PermissionDenied("仅支持API接入设备")
        data = await gateway.request(
            "PUT",
            f"/devices/{args.device_code}/parameters",
            {"target": args.target, "load_pct": args.load_pct},
        )
        return {"device_code": args.device_code, "state": data, "persistence": "runtime_only"}

    return bind_tool(
        "configure_gateway_device",
        "仅在用户明确要求时设置API接入设备目标值和负载百分比，先查询能力范围。",
        GatewayConfigureArgs,
        configure,
    )
