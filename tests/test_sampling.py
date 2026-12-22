import pytest

from zhivai.llm.sampling import SamplingProfile, get_profile


def test_sampling_profiles_match_task_and_preserve_optional_seed() -> None:
    extract = get_profile("extract")
    assert extract.temperature == extract.frequency_penalty == extract.presence_penalty == 0
    assert extract.max_tokens == 256
    assert get_profile("classify").max_tokens == 16
    assert get_profile("chat").temperature > get_profile("summary").temperature
    assert "seed" not in extract.parameters()
    assert extract.parameters(0)["seed"] == 0


@pytest.mark.parametrize(
    "kwargs", [{"temperature": -1}, {"top_p": 0}, {"presence_penalty": 3}, {"max_tokens": 0}]
)
def test_invalid_sampling_parameters(kwargs: dict[str, float]) -> None:
    with pytest.raises(ValueError):
        SamplingProfile(**kwargs)  # type: ignore[arg-type]


def test_unknown_profile() -> None:
    with pytest.raises(ValueError, match="未知采样配置"):
        get_profile("missing")
