import pytest

from zhivai.llm.capacity import ModelProfile, kv_cache_gib


@pytest.mark.parametrize(
    ("heads", "tokens", "batch", "expected"),
    [
        (32, 8192, 1, 4.0),
        (8, 8192, 1, 1.0),
        (8, 32768, 1, 4.0),
        (8, 32768, 8, 32.0),
    ],
)
def test_cache_scales_with_heads_tokens_and_batch(
    heads: int, tokens: int, batch: int, expected: float
) -> None:
    assert kv_cache_gib(32, heads, 128, tokens, batch) == expected


def test_model_capacity_respects_weights_window_and_headroom() -> None:
    profile = ModelProfile("example", 32, 8, 128, 16, 32768)
    assert profile.cache_bytes_per_token == 131072
    assert profile.max_concurrency(48, 8192) == 27
    assert profile.max_concurrency(48, 32768) == 6
    assert profile.max_concurrency(12, 8192) == 0

    with pytest.raises(ValueError):
        profile.max_concurrency(48, 32769)
    with pytest.raises(ValueError):
        profile.max_concurrency(48, 8192, 1.1)
    with pytest.raises(ValueError):
        kv_cache_gib(32, 0, 128, 8192)
