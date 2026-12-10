"""设备查询契约与可独立运行的内存实现。"""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Literal, Protocol, TypedDict, Unpack, runtime_checkable

from zhivai.schemas.alarm import AlarmSeverity

type DeviceStatus = Literal["online", "offline", "unknown"]


class DeviceFilter(TypedDict, total=False):
    site: str
    status: DeviceStatus
    severity: AlarmSeverity
    limit: int


@dataclass(frozen=True, slots=True)
class Device:
    device_id: str
    site: str
    status: DeviceStatus
    severity: AlarmSeverity | None = None


@runtime_checkable
class DeviceSource(Protocol):
    def fetch(self, device_id: str) -> Device | None: ...

    def list(self, **filters: Unpack[DeviceFilter]) -> Sequence[Device]: ...


class MemorySource:
    def __init__(self, devices: Iterable[Device]) -> None:
        self._by_id = {device.device_id: device for device in devices}

    def fetch(self, device_id: str) -> Device | None:
        return self._by_id.get(device_id)

    def list(self, **filters: Unpack[DeviceFilter]) -> Sequence[Device]:
        site = filters.get("site")
        status = filters.get("status")
        severity = filters.get("severity")
        limit = filters.get("limit")
        if limit is not None and limit < 0:
            raise ValueError("limit 必须大于或等于 0")

        matched = [
            device
            for device in self._by_id.values()
            if (site is None or device.site == site)
            and (status is None or device.status == status)
            and (severity is None or device.severity == severity)
        ]
        return matched[:limit]


def offline_devices(source: DeviceSource, site: str) -> list[str]:
    return [device.device_id for device in source.list(site=site, status="offline")]


if __name__ == "__main__":
    source = MemorySource(
        [
            Device("edge-001", "华东-1", "offline"),
            Device("edge-002", "华东-1", "online"),
            Device("edge-003", "华北-2", "offline"),
        ]
    )
    print(offline_devices(source, "华东-1"))
