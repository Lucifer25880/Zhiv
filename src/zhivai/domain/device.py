"""不可变的设备快照。"""

import json
from collections.abc import Iterator
from dataclasses import dataclass, replace
from enum import StrEnum

from zhivai.domain.alarm import AlarmSeverity


class DeviceStatus(StrEnum):
    ONLINE = "online"
    OFFLINE = "offline"
    UNKNOWN = "unknown"


@dataclass(frozen=True, slots=True, kw_only=True)
class Device:
    device_id: str
    site: str
    status: DeviceStatus = DeviceStatus.UNKNOWN
    severity: AlarmSeverity | None = None
    tags: tuple[str, ...] = ("untagged",)
    firmware: str = "unknown"

    def __post_init__(self) -> None:
        prefix, _, suffix = self.device_id.partition("-")
        if prefix not in {"edge", "gw"} or not suffix.strip():
            raise ValueError(f"非法设备编号: {self.device_id}")
        object.__setattr__(self, "status", DeviceStatus(self.status))

    @property
    def is_alerting(self) -> bool:
        return self.status is DeviceStatus.OFFLINE

    def __iter__(self) -> Iterator[tuple[str, str]]:
        """提供日志所需的设备标识、站点和状态。"""
        yield "device_id", self.device_id
        yield "site", self.site
        yield "status", str(self.status)


if __name__ == "__main__":
    device = Device(device_id="edge-001", site="华东-1", status=DeviceStatus.OFFLINE)
    print(device)
    print(f"去重后 {len({device, replace(device)})} 台，离线告警={device.is_alerting}")
    print(json.dumps(dict(device), ensure_ascii=False))
    print(f"固件版本: {device.firmware} -> {replace(device, firmware='1.2.0').firmware}")
