import json
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from zhivai.core.settings import Settings
from zhivai.llm.prompt_eval import evaluate, load_cases
from zhivai.llm.prompts import PromptRegistry, get_registry, pick_prompt_version


def test_registry_versions_and_variables() -> None:
    registry = get_registry()
    baseline = registry.get("cause_structured")
    candidate = registry.get("cause_structured", 2)
    assert baseline.ref == "cause_structured@1"
    assert baseline.content_hash != candidate.content_hash
    user = registry.get("cause_user")
    with pytest.raises(ValueError, match="data"):
        user.render()
    assert "$data" in user.render(data="$data")
    with pytest.raises(ValueError, match="未注册"):
        registry.get("cause_structured", 99)


def test_registry_rejects_invalid_and_duplicate_templates(tmp_path: Path) -> None:
    item = {"id": "test", "version": 1, "required": [], "changelog": "test", "template": "$data"}
    path = tmp_path / "a.json"
    path.write_text(json.dumps(item), encoding="utf-8")
    with pytest.raises(ValueError, match="required"):
        PromptRegistry(tmp_path)
    item["required"] = ["data"]
    path.write_text(json.dumps(item), encoding="utf-8")
    (tmp_path / "b.json").write_text(json.dumps(item), encoding="utf-8")
    with pytest.raises(ValueError, match="重复"):
        PromptRegistry(tmp_path)


def test_stable_rollout() -> None:
    subjects = [f"user-{index}" for index in range(100)]
    assignments = [pick_prompt_version(subject, 20) for subject in subjects]
    assert assignments == [pick_prompt_version(subject, 20) for subject in subjects]
    assert 5 <= assignments.count(2) <= 35
    assert all(pick_prompt_version(subject, 0) == 1 for subject in subjects)
    assert all(pick_prompt_version(subject, 100) == 2 for subject in subjects)
    with pytest.raises(ValueError):
        pick_prompt_version("user", 101)


async def test_regression_metrics_and_versions(monkeypatch: pytest.MonkeyPatch) -> None:
    cases = load_cases(Path(__file__).parent / "data" / "prompt_regression.jsonl")
    assert len(cases) == 20
    assert {case.category for case in cases} == {"typical", "simulated_badcase", "boundary", "injection"}
    valid = {
        "text": '{"cause":"bearing_wear","confidence":1,"evidence":[]}',
        "finish_reason": "stop",
        "completion_tokens": 30,
    }
    invalid = {**valid, "text": "not json", "completion_tokens": 10}
    model = AsyncMock(side_effect=[valid, invalid] * 2)
    monkeypatch.setattr("zhivai.llm.prompt_eval.probe", model)
    for version in (1, 2):
        result = await evaluate(Settings(), cases[:2], version)
        assert result == {
            "prompt_ref": f"cause_structured@{version}",
            "cases": 2,
            "accuracy": 0.5,
            "parse_ok": 0.5,
            "avg_out_tokens": 20,
            "token_samples": 2,
        }
    assert [call.kwargs["prompt_version"] for call in model.await_args_list] == [1, 1, 2, 2]
