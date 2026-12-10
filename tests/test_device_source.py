import pytest

from zhivai.services.device_source import Device, DeviceSource, MemorySource, offline_devices


def test_memory_source_filters_before_applying_limit() -> None:
    matching = Device("edge-003", "east", "offline", "warning")
    source: DeviceSource = MemorySource(
        [
            Device("edge-001", "east", "offline", "info"),
            Device("edge-002", "west", "offline", "warning"),
            matching,
            Device("edge-004", "east", "offline", "warning"),
        ]
    )

    assert source.fetch("edge-003") == matching
    assert source.fetch("missing") is None
    assert source.list(site="east", status="offline", severity="warning", limit=1) == [matching]
    assert not source.list(limit=0)
    assert offline_devices(source, "east") == ["edge-001", "edge-003", "edge-004"]


def test_negative_limit_is_rejected() -> None:
    with pytest.raises(ValueError, match="limit"):
        MemorySource([]).list(limit=-1)
