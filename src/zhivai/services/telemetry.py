"""Historical and simulated telemetry with explicit provenance."""

from datetime import UTC, datetime, timedelta
from math import sin

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from zhivai.core.exceptions import ServiceUnavailable
from zhivai.db.models import DeviceTelemetry
from zhivai.schemas.device import DeviceRead
from zhivai.services.device_gateway import DeviceGateway

METROPT_URL = "https://archive.ics.uci.edu/dataset/791/metropt+3+dataset"
UCONN_URL = "https://digitalcommons.lib.uconn.edu/reil_datasets/7/"


async def read_telemetry(
    session: AsyncSession,
    device: DeviceRead,
    hours: int = 24,
    end: datetime | None = None,
    elapsed_hour: int | None = None,
    gateway: DeviceGateway | None = None,
) -> dict[str, object]:
    result: dict[str, object] = {
        "device_code": device.code,
        "name": device.name,
        "source": device.source,
        "status": device.status.value,
        "source_ref": device.source_ref,
        "mode": "historical" if device.source in {"metropt", "uconn"} else device.source,
        "points": [],
    }
    if device.source == "external":
        if gateway is None:
            raise ServiceUnavailable("外部设备网关未配置")
        if end is not None or elapsed_hour is not None:
            result["note"] = "设备接口仅支持最近采样窗口。"
            return result
        remote = await gateway.telemetry(device.code, limit=min(60, hours * 60))
        result.update(
            points=remote["points"],
            note="设备接口最近采样，每秒更新。",
            mode="external",
            environment=remote.get("environment", "simulation"),
        )
        return result
    if device.source == "simulated":
        now = datetime.now(UTC)
        if end is not None:
            result["note"] = "模拟器仅提供当前生成的读数，不保存过去的读数。"
            return result
        running = device.status == "online"
        phase = sin(now.timestamp() / 75 + device.id)
        values = {
            "temperature_c": round(42 + 7 * phase if running else 25, 2),
            "vibration_mm_s": round(2.1 + 0.5 * phase if running else 0, 2),
            "motor_current_a": round(6 + phase if running else 0, 2),
        }
        result["points"] = [
            {
                "observed_at": now.isoformat(),
                "samples": 1,
                "metrics": {
                    key: {"mean": value, "min": value, "max": value} for key, value in values.items()
                },
            }
        ]
        result["note"] = "程序生成的模拟读数。设备启停由台账状态控制。"
        return result
    if device.source == "manual":
        result["note"] = "手工台账设备，没有监测数据。"
        return result
    if device.source == "uconn":
        if end is not None:
            result["note"] = "UConn 不提供真实日历时间，请使用相对起点的小时数查询。"
            return result
        if elapsed_hour is not None:
            end = datetime(1970, 1, 1) + timedelta(hours=elapsed_hour)
    coverage = (
        await session.execute(
            select(
                func.min(DeviceTelemetry.observed_at),
                func.max(DeviceTelemetry.observed_at),
                func.count(),
                func.sum(DeviceTelemetry.samples),
            ).where(DeviceTelemetry.device_id == device.id)
        )
    ).one()
    first, last, buckets, samples = coverage
    if first is not None and last is not None:
        result["coverage"] = {
            "hourly_buckets": buckets,
            "samples": samples,
            "first": int((first - datetime(1970, 1, 1)).total_seconds() // 3600)
            if device.source == "uconn"
            else first.isoformat(),
            "last": int((last - datetime(1970, 1, 1)).total_seconds() // 3600)
            if device.source == "uconn"
            else last.isoformat(),
        }
    if end is None:
        end = last
    if end is None:
        result["note"] = "历史数据尚未导入。"
        return result
    end = end.astimezone(UTC).replace(tzinfo=None) if end.tzinfo else end
    end = end.replace(minute=0, second=0, microsecond=0)
    start = end - timedelta(hours=hours)
    rows = (
        await session.scalars(
            select(DeviceTelemetry)
            .where(
                DeviceTelemetry.device_id == device.id,
                DeviceTelemetry.observed_at > start,
                DeviceTelemetry.observed_at <= end,
            )
            .order_by(DeviceTelemetry.observed_at)
        )
    ).all()
    result["points"] = [
        {"observed_at": row.observed_at.isoformat(), "samples": row.samples, "metrics": row.metrics}
        for row in rows
    ]
    result["note"] = "真实历史传感器记录按小时聚合，时间沿用原始数据集，不代表当前设备状态。"
    if device.source == "uconn":
        result["points"] = [
            {
                "elapsed_hour": int((row.observed_at - datetime(1970, 1, 1)).total_seconds() // 3600),
                "samples": row.samples,
                "metrics": row.metrics,
            }
            for row in rows
        ]
        result["note"] = "UConn 真实现场振动监测；时间是距设备匿名起点的小时数，采样数是各通道记录数之和。"
    if device.source == "metropt":
        result["dataset_reported_failures"] = [
            {"start": "2020-04-18T00:00:00", "end": "2020-04-18T23:59:00", "event": "air leak"},
            {"start": "2020-05-29T23:30:00", "end": "2020-05-30T06:00:00", "event": "air leak"},
            {"start": "2020-06-05T10:00:00", "end": "2020-06-07T14:30:00", "event": "air leak"},
            {"start": "2020-07-15T14:30:00", "end": "2020-07-15T19:00:00", "event": "air leak"},
        ]
    return result
