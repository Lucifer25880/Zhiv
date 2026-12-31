"""Write operations require explicit user intent and an independently confirmed proposal."""

import re
from dataclasses import dataclass

from zhivai.security.guard import scan

WRITE_TOOLS = frozenset({"control_device", "configure_gateway_device"})
_INTENT = {
    "start": re.compile(r"启动|开启|开机|开动|start", re.I),
    "stop": re.compile(r"停止|停机|关闭|关停|停掉|stop", re.I),
    "configure": re.compile(r"调整|修改|设定|设置|调至|调到|改为|configure|set\s+parameter", re.I),
}
_READ_ONLY = re.compile(
    r"只查询|仅查询|只读|不执行|不要.{0,8}(?:操作|控制|启动|停止|调整|修改)|(?:是否|能否|可以|支持|怎么|如何).{0,12}(?:启动|停止|调整|控制)|(?:启动|停止|控制).{0,8}(?:吗|么|？)|禁止|^(?:请)?(?:查询|查看|统计|了解|检查).*(?:状态|数量|参数|能力)",
    re.I,
)


@dataclass(frozen=True, slots=True)
class ToolPolicy:
    actions: frozenset[str]
    signals: tuple[str, ...]

    @classmethod
    def for_question(cls, question: str) -> "ToolPolicy":
        signals = scan(question)
        actions = (
            frozenset()
            if signals or _READ_ONLY.search(question)
            else frozenset(action for action, pattern in _INTENT.items() if pattern.search(question))
        )
        return cls(actions, signals)

    def permits(self, name: str, args: dict[str, object]) -> bool:
        if name == "control_device":
            return str(args.get("action")) in self.actions
        if name == "configure_gateway_device":
            return "configure" in self.actions
        return True
