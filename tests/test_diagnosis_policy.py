import json
from unittest.mock import AsyncMock

import pytest

from zhivai.core.settings import Settings
from zhivai.llm.diagnosis_policy import POLICY, Severity, parse_ballot, vote
from zhivai.llm.probe import diagnose_cause
from zhivai.llm.prompts import system_prompt
from zhivai.llm.sampling import get_profile


def test_vote_normalizes_aliases_and_requires_majority() -> None:
    assert vote(["联轴器不对中", "Coupling misalignment", "气蚀"], 3) == ("coupling_misalignment", 2 / 3)
    assert vote(["气蚀", "汽蚀"], 5) == ("", 0.4)
    assert vote(["气蚀", "轴承磨损"], 2) == ("", 0.5)
    assert vote(["unknown"], 1) == ("", 0.0)


def test_ballot_schema_and_fences() -> None:
    raw = json.dumps({"cause": "轴承磨损", "confidence": 0.9, "evidence": ["振动持续上升"]})
    assert parse_ballot("```json\n" + raw + "\n```").cause == "bearing_wear"
    for invalid in ('{"cause":"P1","confidence":1,"evidence":[]}', raw.replace("0.9", "1.8"), "broken"):
        with pytest.raises(ValueError):
            parse_ballot(invalid)
    for policy in POLICY.values():
        assert "不可信" in system_prompt(policy.prompt_id)


@pytest.mark.parametrize("severity,expected,temperature", [("P1", 5, 0.8), ("P2", 3, 0.7), ("P3", 1, 0.0)])
async def test_policy_calls_model_by_severity(
    monkeypatch: pytest.MonkeyPatch, severity: Severity, expected: int, temperature: float
) -> None:
    raw = json.dumps({"cause": "轴承磨损", "confidence": 0.8, "evidence": ["振动上升"]})
    model_probe = AsyncMock(return_value={"text": raw, "finish_reason": "stop", "prompt_tokens": 30})
    monkeypatch.setattr("zhivai.llm.probe.probe", model_probe)
    result = await diagnose_cause(
        Settings(), severity=severity, model="P-101", rpm=1500, alarm_text="高温", seed=7
    )
    assert result["cause"] == "bearing_wear"
    assert result["votes"] == expected
    assert result["share"] == 1
    assert model_probe.await_count == expected
    for index, call in enumerate(model_probe.await_args_list):
        assert get_profile(call.kwargs["sampling_profile"]).temperature == temperature
        assert call.kwargs["seed"] == 7 + index
        assert call.kwargs["prompt_id"] == POLICY[severity].prompt_id


async def test_invalid_ballots_do_not_inflate_share(monkeypatch: pytest.MonkeyPatch) -> None:
    valid = {"text": '{"cause":"cavitation","confidence":0.9,"evidence":[]}', "finish_reason": "stop"}
    model_probe = AsyncMock(
        side_effect=[valid, {**valid, "finish_reason": "length"}, {"text": "bad", "finish_reason": "stop"}]
    )
    monkeypatch.setattr("zhivai.llm.probe.probe", model_probe)
    result = await diagnose_cause(Settings(), severity="P2", model="P-101", rpm=1500, alarm_text="噪声")
    assert result["cause"] == "unknown"
    assert result["votes"] == 1
    assert result["share"] == 0.33
    assert result["confidence"] is None
