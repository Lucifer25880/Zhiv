"""Versioned device diagnosis output."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from zhivai.schemas.device import DeviceCode

ShortText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=280)]


class DiagnosisReport(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    device_code: DeviceCode
    severity: Literal["low", "medium", "high", "unknown"]
    probable_cause: ShortText | None
    confidence: Annotated[float, Field(ge=0, le=1)]
    evidence_ids: Annotated[list[str], Field(max_length=4)]
    next_action: ShortText

    @model_validator(mode="after")
    def check_evidence(self) -> "DiagnosisReport":
        if self.severity != "unknown" and not self.evidence_ids:
            raise ValueError("已分级的结论必须引用证据")
        if self.probable_cause is not None and not self.evidence_ids:
            raise ValueError("可能原因必须引用证据")
        return self
