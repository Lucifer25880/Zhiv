"""只读设备台账查询工具。"""

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from zhivai.schemas.device import DeviceCode
from zhivai.services.device_cache import DeviceCache
from zhivai.services.device_service import DeviceService
from zhivai.services.tools.registry import ToolSpec, bind_tool


class DeviceStatusArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    device_code: DeviceCode = Field(description="完整设备编号，例如 ZH-A-000001")


def device_status_tool(factory: async_sessionmaker[AsyncSession], cache: DeviceCache) -> ToolSpec:
    async def get_status(args: DeviceStatusArgs) -> dict[str, object]:
        # 每个并行工具调用独立使用 SQLAlchemy 会话。
        async with factory() as session:
            device = await DeviceService(session, cache).get_by_code(args.device_code)
        return {
            "device_code": device.code,
            "name": device.name,
            "workshop": device.workshop,
            "status": device.status.value,
            "updated_at": device.updated_at.isoformat(),
            "source": "设备台账",
        }

    return bind_tool(
        "get_device_status",
        "按完整编号查询设备台账状态和更新时间；不提供实时传感器数值。",
        DeviceStatusArgs,
        get_status,
    )
