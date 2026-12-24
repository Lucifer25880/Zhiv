"""Reviewable work order draft."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, StringConstraints

from zhivai.schemas.device import DeviceCode
from zhivai.schemas.diagnosis import ShortText


class WorkOrderDraft(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    device_code: DeviceCode
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=128)]
    priority: Literal["low", "medium", "high"]
    description: ShortText
