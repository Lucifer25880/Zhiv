"""设备接口的输入与输出。"""

from datetime import UTC, datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, computed_field, field_validator

from zhivai.domain.device import DeviceStatus

DeviceCode = Annotated[str, StringConstraints(pattern=r"^ZH-[A-Z]-[0-9]{6}$")]
DeviceName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]
Workshop = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=32)]


class DeviceCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: DeviceCode
    name: DeviceName
    workshop: Workshop
    status: DeviceStatus = DeviceStatus.OFFLINE
    source: Literal["manual", "simulated"] = "manual"


class DeviceUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: DeviceName | None = None
    workshop: Workshop | None = None
    status: DeviceStatus | None = None

    @field_validator("name", "workshop", "status")
    @classmethod
    def reject_null(cls, value: str | None) -> str:
        if value is None:
            raise ValueError("字段可以省略，不能为 null")
        return value


class DeviceRead(BaseModel):
    model_config = ConfigDict(from_attributes=True, frozen=True)

    id: int
    code: DeviceCode
    name: str
    workshop: str
    status: DeviceStatus
    source: Literal["manual", "simulated", "metropt", "uconn", "external"] = "manual"
    source_ref: str | None = None
    created_at: datetime
    updated_at: datetime

    @field_validator("created_at", "updated_at")
    @classmethod
    def as_utc(cls, value: datetime) -> datetime:
        return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def display_name(self) -> str:
        return f"{self.code} · {self.name}"


class DeviceListOut(BaseModel):
    items: list[DeviceRead]
    next_cursor: int | None = Field(ge=1)
    total: int = Field(ge=0)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def has_more(self) -> bool:
        return self.next_cursor is not None
