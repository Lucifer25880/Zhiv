"""按告警等级分配诊断采样次数并汇总有效根因票。"""

from collections import Counter
from dataclasses import dataclass
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

from zhivai.llm.prompts import PromptId

Severity = Literal["P1", "P2", "P3"]


@dataclass(frozen=True, slots=True)
class DiagnosisPolicy:
    votes: int
    profile: str
    prompt_id: PromptId


POLICY: dict[Severity, DiagnosisPolicy] = {
    "P1": DiagnosisPolicy(5, "cause_p1", "cause_structured"),
    "P2": DiagnosisPolicy(3, "cause_p2", "cause_structured"),
    "P3": DiagnosisPolicy(1, "extract", "cause_direct"),
}

ALIASES = {
    "轴承磨损": "bearing_wear",
    "联轴器不对中": "coupling_misalignment",
    "联轴器对中不良": "coupling_misalignment",
    "气蚀": "cavitation",
    "汽蚀": "cavitation",
    "电机故障": "motor_fault",
    "传感器异常": "sensor_fault",
    "资料不足": "unknown",
}
CAUSES = frozenset(ALIASES.values())


def normalize(label: str) -> str:
    key = "_".join(label.strip().lower().split())
    return ALIASES.get(key, key)


def vote(labels: list[str], planned: int) -> tuple[str, float]:
    if planned < 1 or len(labels) > planned:
        raise ValueError("计划票数无效")
    normalized = map(normalize, labels)
    counts = Counter(cause for cause in normalized if cause in CAUSES and cause != "unknown")
    if not counts:
        return "", 0.0
    cause, count = counts.most_common(1)[0]
    share = count / planned
    return (cause if share > 0.5 else ""), share


class CauseBallot(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    cause: str
    confidence: Annotated[float, Field(ge=0, le=1)]
    evidence: list[Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]] = (
        Field(max_length=3)
    )

    @field_validator("cause")
    @classmethod
    def validate_cause(cls, value: str) -> str:
        cause = normalize(value)
        if cause not in CAUSES:
            raise ValueError("未知根因标签")
        return cause


def parse_ballot(raw: str) -> CauseBallot:
    lines = raw.strip().splitlines()
    if len(lines) >= 3 and lines[0].lower() in ("```json", "```") and lines[-1] == "```":
        raw = "\n".join(lines[1:-1])
    return CauseBallot.model_validate_json(raw)
