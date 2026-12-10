"""告警 JSON 的解析入口。"""

from typing import Literal, overload

from pydantic import BaseModel, TypeAdapter

from zhivai.domain.alarm import AlarmSeverity as AlarmSeverity


class Alarm(BaseModel):
    device_id: str
    severity: AlarmSeverity


_json_object = TypeAdapter(dict[str, object])


@overload
def parse_alarm(raw: str, *, raw_json: Literal[False] = False) -> Alarm: ...


@overload
def parse_alarm(raw: str, *, raw_json: Literal[True]) -> dict[str, object]: ...


@overload
def parse_alarm(raw: str, *, raw_json: bool) -> Alarm | dict[str, object]: ...


def parse_alarm(raw: str, *, raw_json: bool = False) -> Alarm | dict[str, object]:
    """解析告警。原始模式只校验输入是 JSON 对象，并保留所有字段。"""
    if raw_json:
        return _json_object.validate_json(raw)
    return Alarm.model_validate_json(raw)
