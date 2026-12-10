import pytest

from zhivai.domain.device import Device, DeviceStatus
from zhivai.services.device_source import DeviceSource, MemorySource, offline_devices


def test_memory_source_filters_before_applying_limit() -> None:
    matching = Device(device_id="edge-003", site="east", status=DeviceStatus.OFFLINE, severity="warning")
    source: DeviceSource = MemorySource(
        [
            Device(device_id="edge-001", site="east", status=DeviceStatus.OFFLINE, severity="info"),
            Device(device_id="edge-002", site="west", status=DeviceStatus.OFFLINE, severity="warning"),
            matching,
            Device(device_id="edge-004", site="east", status=DeviceStatus.OFFLINE, severity="warning"),
        ]
    )

    assert source.fetch("edge-003") == matching
    assert source.fetch("missing") is None
    assert source.list(site="east", status="offline", severity="warning", limit=1) == [matching]
    assert source.list(site="east", status=DeviceStatus.OFFLINE, severity="warning", limit=1) == [matching]
    assert not source.list(limit=0)
    assert offline_devices(source, "east") == ["edge-001", "edge-003", "edge-004"]


def test_negative_limit_is_rejected() -> None:
    with pytest.raises(ValueError, match="limit"):
        MemorySource([]).list(limit=-1)
