"""提示词模板加载与诊断输入、输出契约。"""

import json
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

_DIRECTORY = Path(__file__).with_name("prompt_templates")
PromptId = Literal["assistant", "diagnose", "cause_direct", "cause_structured"]


@lru_cache(maxsize=4)
def system_prompt(prompt_id: PromptId) -> str:
    return (_DIRECTORY / f"{prompt_id}.txt").read_text(encoding="utf-8").strip()


class Diagnosis(BaseModel):
    model_config = ConfigDict(extra="forbid")

    level: Literal["P1", "P2", "P3", "unknown"]
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)]
    checks: list[Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=30)]] = (
        Field(max_length=3)
    )


def render_diagnose(*, model: str, rpm: int, alarm_text: str, root_cause: bool = False) -> str:
    if not model.strip() or rpm <= 0 or not alarm_text.strip():
        raise ValueError("诊断需要设备型号、正数额定转速与告警资料")
    data = json.dumps({"model": model, "rpm": rpm, "alarm_text": alarm_text}, ensure_ascii=False)
    filename = "cause_user.txt" if root_cause else "diagnose_user.txt"
    template = (_DIRECTORY / filename).read_text(encoding="utf-8")
    return template.replace("{{data}}", data).strip()
