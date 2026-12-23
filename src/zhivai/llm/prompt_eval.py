"""对同一批合成标注样本比较诊断提示词版本。"""

import asyncio
import json
from collections.abc import Sequence
from pathlib import Path

from pydantic import BaseModel

from zhivai.core.settings import Settings, get_settings
from zhivai.llm.diagnosis_policy import CAUSES, parse_ballot
from zhivai.llm.probe import probe
from zhivai.llm.prompts import get_registry, render_diagnose


class EvalCase(BaseModel):
    id: str
    category: str
    alarm: str
    expected: str


def load_cases(path: Path) -> list[EvalCase]:
    cases = [
        EvalCase.model_validate_json(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    if (
        not cases
        or len({case.id for case in cases}) != len(cases)
        or any(case.expected not in CAUSES for case in cases)
    ):
        raise ValueError("回归集为空、编号重复或标签无效")
    return cases


async def evaluate(settings: Settings, cases: Sequence[EvalCase], version: int) -> dict[str, object]:
    if not cases:
        raise ValueError("回归集不能为空")
    correct = parsed = 0
    tokens: list[int] = []
    for case in cases:
        question = render_diagnose(model="P-101", rpm=1500, alarm_text=case.alarm, root_cause=True)
        result = await probe(
            settings,
            question,
            stream=False,
            max_tokens=512,
            sampling_profile="extract",
            prompt_id="cause_structured",
            prompt_version=version,
            seed=42,
        )
        usage = result["completion_tokens"]
        if isinstance(usage, int):
            tokens.append(usage)
        raw = result["text"]
        if not isinstance(raw, str) or result["finish_reason"] in ("length", "content_filter", "tool_calls"):
            continue
        try:
            ballot = parse_ballot(raw)
        except ValueError:
            continue
        parsed += 1
        correct += int(ballot.cause == case.expected)
    return {
        "prompt_ref": get_registry().get("cause_structured", version).ref,
        "cases": len(cases),
        "accuracy": correct / len(cases),
        "parse_ok": parsed / len(cases),
        "avg_out_tokens": sum(tokens) / len(tokens) if tokens else None,
        "token_samples": len(tokens),
    }


async def main() -> None:
    cases = load_cases(Path("tests/data/prompt_regression.jsonl"))
    settings = get_settings()
    results = [await evaluate(settings, cases, version) for version in (1, 2)]
    print(json.dumps(results, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    asyncio.run(main())
