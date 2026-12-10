import pytest
from pydantic import ValidationError

from zhivai.schemas.alarm import parse_alarm
from zhivai.services.alarm_buffer import AlarmBuffer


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


def test_alarm_buffer_saves_successful_batch_and_propagates_errors() -> None:
    buffer = AlarmBuffer()
    first = parse_alarm('{"device_id":"edge-001","severity":"warning"}')
    second = parse_alarm('{"device_id":"edge-002","severity":"critical"}')

    with buffer as pending:
        pending.append(first)
    assert buffer.alarms == (first,)

    with pytest.raises(ValueError, match="bad batch"), buffer as pending:
        pending.append(second)
        raise ValueError("bad batch")
    assert buffer.alarms == (first,)

    with buffer as pending:
        pending.append(second)
    assert buffer.alarms == (second,)
