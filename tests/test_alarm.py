import pytest
from pydantic import ValidationError

from zhivai.schemas.alarm import parse_alarm


def test_parse_alarm_supports_validated_and_raw_modes() -> None:
    raw = '{"device_id":"edge-001","severity":"warning","details":{"reading":42}}'

    assert parse_alarm(raw).model_dump() == {"device_id": "edge-001", "severity": "warning"}
    assert parse_alarm(raw, raw_json=True) == {
        "device_id": "edge-001",
        "severity": "warning",
        "details": {"reading": 42},
    }


def test_parse_alarm_applies_validation_for_the_selected_mode() -> None:
    raw = '{"device_id":"edge-001","severity":"warn"}'
    with pytest.raises(ValidationError, match="severity"):
        parse_alarm(raw)

    assert parse_alarm(raw, raw_json=True)["severity"] == "warn"
    with pytest.raises(ValidationError):
        parse_alarm("[]", raw_json=True)
