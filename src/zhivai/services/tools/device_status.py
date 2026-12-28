"""只读设备台账查询工具。"""

from datetime import UTC, datetime
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from zhivai.repositories.device import DeviceRepository
from zhivai.schemas.device import DeviceCode, Workshop
from zhivai.services.device_cache import DeviceCache
from zhivai.services.device_gateway import DeviceGateway
from zhivai.services.device_service import DeviceService
from zhivai.services.tools.registry import ToolSpec, bind_tool


class DeviceStatusArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    device_code: DeviceCode = Field(description="完整设备编号，例如 ZH-A-000001")


def device_status_tool(
    factory: async_sessionmaker[AsyncSession], cache: DeviceCache, gateway: DeviceGateway | None = None
) -> ToolSpec:
    async def get_status(args: DeviceStatusArgs) -> dict[str, object]:
        # 每个并行工具调用独立使用 SQLAlchemy 会话。
        async with factory() as session:
            device = await DeviceService(session, cache, gateway).get_by_code(args.device_code)
        return {
            "device_code": device.code,
            "name": device.name,
            "workshop": device.workshop,
            "status": device.status.value,
            "updated_at": device.updated_at.isoformat(),
            "source": device.source,
            "source_ref": device.source_ref,
        }

    return bind_tool(
        "get_device_status",
        "按完整编号查询设备台账状态和更新时间；不提供实时传感器数值。",
        DeviceStatusArgs,
        get_status,
    )


class DeviceSearchArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    query: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=32)]


def device_search_tool(
    factory: async_sessionmaker[AsyncSession], cache: DeviceCache, gateway: DeviceGateway | None = None
) -> ToolSpec:
    async def find(args: DeviceSearchArgs) -> dict[str, object]:
        async with factory() as session:
            page = await DeviceService(session, cache, gateway).list(
                limit=10, cursor=None, q=args.query, workshop=None
            )
        return {
            "items": [
                {
                    "device_code": item.code,
                    "name": item.name,
                    "source": item.source,
                    "status": item.status.value,
                }
                for item in page.items
            ],
            "has_more": page.has_more,
        }

    return bind_tool(
        "find_devices", "按设备名称或编号搜索台账，返回最多10台设备及其来源。", DeviceSearchArgs, find
    )


class DeviceCountArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    workshop: Workshop | None = None


def device_count_tool(
    factory: async_sessionmaker[AsyncSession], gateway: DeviceGateway | None = None
) -> ToolSpec:
    async def count(args: DeviceCountArgs) -> dict[str, object]:
        gateway_online = await gateway.sync() if gateway else None
        async with factory() as session:
            by_source = await DeviceRepository(session).count_by_source_status(
                args.workshop, external_only=gateway is not None
            )
        counts = {
            status: sum(row[status] for row in by_source.values())
            for status in ("online", "offline", "unknown")
        }
        return {
            "counts": counts,
            "total": sum(counts.values()),
            "by_source": by_source,
            "workshop": args.workshop,
            "source": "已注册设备与API网关状态" if gateway else "设备台账",
            "observed_at": datetime.now(UTC).isoformat(),
            "gateway_connected": gateway_online,
            "status_semantics": (
                "本设备网关的状态约定：online=运行中，offline=已停止，unknown=状态未知。"
                "gateway_connected 仅表示网关同步连接是否成功，设备停止时仍可尝试启动。"
                if gateway
                else "设备台账登记状态。"
            ),
            **({"control_commands": ["start", "stop"], "parameter_configuration": True} if gateway else {}),
        }

    return bind_tool(
        "count_devices_by_status",
        "统计设备台账的设备总数及在线、离线、未知数量；可按完整车间名筛选。回答数量问题时优先使用。",
        DeviceCountArgs,
        count,
    )
