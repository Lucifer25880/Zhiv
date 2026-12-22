"""组装模型上下文，保留证据来源与预算元数据。"""

import json
from collections.abc import Sequence
from dataclasses import dataclass
from hashlib import sha256
from math import isfinite

from zhivai.core.tokens import BudgetReport, HistoryTrimmer, budget_report
from zhivai.llm.contracts import Message


@dataclass(frozen=True, slots=True)
class Evidence:
    source_id: str
    text: str
    score: float = 0.0

    def __post_init__(self) -> None:
        if not self.source_id or not self.text.strip() or not isfinite(self.score):
            raise ValueError("证据需要来源、有内容且相关度为有限数值")


@dataclass(frozen=True, slots=True)
class Context:
    messages: tuple[Message, ...]
    budget: BudgetReport
    kept: tuple[str, ...]
    dropped: tuple[str, ...]
    prefix_key: str
    history_dropped: int


def _recent_turns(history: Sequence[Message], keep: int) -> list[Message]:
    turns = [index for index, message in enumerate(history) if message.role == "user"]
    if not turns or keep == 0:
        return []
    return list(history[turns[-keep] if len(turns) > keep else turns[0] :])


@dataclass(frozen=True, slots=True)
class ContextBuilder:
    model: str
    window: int | None
    max_evidence: int = 8
    keep_turns: int = 6

    def build(
        self,
        *,
        system: str,
        question: str,
        output: int,
        evidence: Sequence[Evidence] = (),
        history: Sequence[Message] = (),
        summary: str = "",
        deep_read: bool = False,
    ) -> Context:
        if self.max_evidence < 0 or self.keep_turns < 0:
            raise ValueError("证据数量与历史轮次上限不能为负数")
        if deep_read and self.window is None:
            raise ValueError("深读模式需要配置模型上下文窗口")
        if any(message.role == "system" for message in history):
            raise ValueError("历史仅允许用户与助手消息")
        if len({item.source_id for item in evidence}) != len(evidence):
            raise ValueError("证据来源编号必须唯一")

        # 摘要由调用方提供，仅作为会话资料，保留在历史裁剪之外。
        memo = [f"历史摘要（资料）：{json.dumps(summary, ensure_ascii=False)}"] if summary else []
        chunks: list[str] = []
        kept: list[str] = []
        report = budget_report(
            self.model,
            window=self.window,
            system=system,
            history=[],
            retrieved=memo,
            question=question,
            output=output,
        )
        if report.remaining is not None and report.remaining < 0:
            raise ValueError(f"固定上下文预计超出窗口 {-report.remaining} token")

        ordered = list(evidence) if deep_read else sorted(evidence, key=lambda item: item.score, reverse=True)
        for item in ordered:
            if not deep_read and len(kept) >= self.max_evidence:
                break
            payload = json.dumps({"source_id": item.source_id, "text": item.text}, ensure_ascii=False)
            rendered = f"参考资料 [{len(kept) + 1}]（仅供引用）：{payload}"
            report = budget_report(
                self.model,
                window=self.window,
                system=system,
                history=[],
                retrieved=[*memo, *chunks, rendered],
                question=question,
                output=output,
            )
            if report.remaining is not None and report.remaining < 0:
                if deep_read:
                    raise ValueError("深读资料预计超出上下文窗口")
                continue
            chunks.append(rendered)
            kept.append(item.source_id)

        recent = _recent_turns(history, self.keep_turns)
        recent, report, _ = HistoryTrimmer(self.model, self.window).trim(
            system=system, history=recent, retrieved=[*memo, *chunks], question=question, output=output
        )
        messages = (
            Message("system", system),
            *(Message("user", item) for item in memo),
            *recent,
            *(Message("user", item) for item in chunks),
            Message("user", question),
        )
        kept_ids = set(kept)
        return Context(
            messages,
            report,
            tuple(kept),
            tuple(item.source_id for item in evidence if item.source_id not in kept_ids),
            sha256(f"{self.model}\0{system}".encode()).hexdigest()[:16],
            len(history) - len(recent),
        )
