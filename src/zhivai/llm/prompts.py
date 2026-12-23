"""提示词模板加载与诊断输入、输出契约。"""

import json
from functools import lru_cache
from hashlib import sha256
from pathlib import Path
from string import Template
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

_DIRECTORY = Path(__file__).with_name("prompt_templates")
PromptId = Literal["assistant", "diagnose", "cause_direct", "cause_structured", "tool_chat"]


class Prompt(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]*$")]
    version: Annotated[int, Field(ge=1)]
    required: tuple[str, ...]
    changelog: str
    template: Annotated[str, StringConstraints(min_length=1)]

    @property
    def ref(self) -> str:
        return f"{self.id}@{self.version}"

    @property
    def content_hash(self) -> str:
        return sha256(self.template.encode()).hexdigest()

    def render(self, **variables: object) -> str:
        missing = set(self.required) - variables.keys()
        if missing:
            raise ValueError(f"{self.ref} 缺少变量: {', '.join(sorted(missing))}")
        return Template(self.template).substitute(**variables)


class PromptRegistry:
    def __init__(self, root: Path) -> None:
        self._items: dict[tuple[str, int], Prompt] = {}
        for path in sorted(root.glob("*.json")):
            item = Prompt.model_validate_json(path.read_text(encoding="utf-8"))
            key = (item.id, item.version)
            template = Template(item.template)
            if key in self._items:
                raise ValueError(f"重复注册: {item.ref}")
            if not template.is_valid() or set(template.get_identifiers()) != set(item.required):
                raise ValueError(f"{item.ref} 模板变量与 required 不一致")
            self._items[key] = item
        if not self._items:
            raise ValueError("提示词注册表为空")

    def get(self, prompt_id: str, version: int = 1) -> Prompt:
        try:
            return self._items[prompt_id, version]
        except KeyError as exc:
            raise ValueError(f"未注册的提示词: {prompt_id}@{version}") from exc


@lru_cache(maxsize=1)
def get_registry() -> PromptRegistry:
    registry = PromptRegistry(_DIRECTORY)
    for prompt_id in ("assistant", "diagnose", "cause_direct", "cause_structured", "tool_chat"):
        registry.get(prompt_id).render()
    for prompt_id in ("diagnose_user", "cause_user"):
        registry.get(prompt_id).render(data="{}")
    registry.get("cause_structured", 2).render()
    return registry


def system_prompt(prompt_id: PromptId, version: int = 1) -> str:
    return get_registry().get(prompt_id, version).render()


def pick_prompt_version(subject: str, rollout: int = 0) -> int:
    if not subject.strip() or not 0 <= rollout <= 100:
        raise ValueError("灰度需要稳定主体标识以及 0-100 的百分比")
    bucket = int(sha256(f"cause-structured-v2:{subject}".encode()).hexdigest()[:8], 16) % 100
    return 2 if bucket < rollout else 1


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
    prompt_id = "cause_user" if root_cause else "diagnose_user"
    return get_registry().get(prompt_id).render(data=data)
