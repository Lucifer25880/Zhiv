import json
from dataclasses import FrozenInstanceError, replace

import pytest

from zhivai.domain.device import Device, DeviceStatus


def test_device_snapshot_is_hashable_and_replaced_without_mutation() -> None:
    offline = Device(device_id="edge-001", site="east", status=DeviceStatus.OFFLINE)
    online = replace(offline, status=DeviceStatus.ONLINE, firmware="1.2.0")

    assert offline == replace(offline)
    assert len({offline, replace(offline), online}) == 2
    assert offline.is_alerting and not online.is_alerting
    assert (offline.firmware, online.firmware) == ("unknown", "1.2.0")
    assert not hasattr(offline, "__dict__")
    with pytest.raises(FrozenInstanceError):
        offline.status = DeviceStatus.ONLINE  # type: ignore[misc]


def test_device_log_fields_are_json_serializable() -> None:
    device = Device(device_id="gw-001", site="华东-1", status=DeviceStatus.OFFLINE)

    expected = {"device_id": "gw-001", "site": "华东-1", "status": "offline"}
    assert json.loads(json.dumps(dict(device))) == expected
    assert json.dumps(device.status) == '"offline"'


@pytest.mark.parametrize("device_id", ["bad-001", "edge-", "gw- "])
def test_device_rejects_invalid_ids(device_id: str) -> None:
    with pytest.raises(ValueError, match="非法设备编号"):
        Device(device_id=device_id, site="east")


def test_device_requires_named_arguments() -> None:
    with pytest.raises(TypeError):
        Device("edge-001", "east")  # type: ignore[call-arg]
