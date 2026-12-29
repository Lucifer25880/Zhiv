"""Trusted provider endpoints and conservative protocol capability declarations."""

from dataclasses import dataclass
from typing import Literal

from zhivai.llm.contracts import Capability

ProviderId = Literal["bailian", "openai", "deepseek", "anthropic"]


@dataclass(frozen=True, slots=True)
class ProviderSpec:
    label: str
    base_url: str
    kind: Literal["openai_compat", "anthropic"]
    capabilities: Capability


PROVIDERS: dict[ProviderId, ProviderSpec] = {
    "bailian": ProviderSpec(
        "阿里云百炼",
        "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "openai_compat",
        Capability(supports_tools=True),
    ),
    "openai": ProviderSpec(
        "OpenAI",
        "https://api.openai.com/v1",
        "openai_compat",
        Capability(supports_tools=True, supports_json=True),
    ),
    "deepseek": ProviderSpec(
        "DeepSeek",
        "https://api.deepseek.com/v1",
        "openai_compat",
        Capability(supports_tools=True, supports_json=True),
    ),
    "anthropic": ProviderSpec(
        "Anthropic", "https://api.anthropic.com/v1", "anthropic", Capability(supports_tools=True)
    ),
}
