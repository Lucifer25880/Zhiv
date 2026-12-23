"""按任务集中管理模型生成参数。"""

from dataclasses import dataclass
from types import MappingProxyType
from typing import NotRequired, TypedDict


class SamplingParameters(TypedDict):
    temperature: float
    top_p: float
    frequency_penalty: float
    presence_penalty: float
    seed: NotRequired[int]


@dataclass(frozen=True, slots=True)
class SamplingProfile:
    temperature: float = 0.0
    top_p: float = 1.0
    frequency_penalty: float = 0.0
    presence_penalty: float = 0.0
    max_tokens: int = 512

    def __post_init__(self) -> None:
        if not 0 <= self.temperature <= 2 or not 0 < self.top_p <= 1:
            raise ValueError("temperature 必须在 [0, 2]，top_p 必须在 (0, 1]")
        if not all(-2 <= penalty <= 2 for penalty in (self.frequency_penalty, self.presence_penalty)):
            raise ValueError("惩罚参数必须在 [-2, 2]")
        if self.max_tokens < 1:
            raise ValueError("max_tokens 必须为正整数")

    def parameters(self, seed: int | None = None) -> SamplingParameters:
        result: SamplingParameters = {
            "temperature": self.temperature,
            "top_p": self.top_p,
            "frequency_penalty": self.frequency_penalty,
            "presence_penalty": self.presence_penalty,
        }
        if seed is not None:
            result["seed"] = seed
        return result


PROFILES = MappingProxyType(
    {
        "extract": SamplingProfile(max_tokens=256),
        "classify": SamplingProfile(max_tokens=16),
        "chat": SamplingProfile(temperature=0.6, top_p=0.9, max_tokens=1024),
        "summary": SamplingProfile(temperature=0.3, max_tokens=800),
        "cause_p1": SamplingProfile(temperature=0.8, max_tokens=512),
        "cause_p2": SamplingProfile(temperature=0.7, max_tokens=512),
    }
)


def get_profile(name: str) -> SamplingProfile:
    try:
        return PROFILES[name]
    except KeyError as exc:
        raise ValueError(f"未知采样配置：{name}") from exc
