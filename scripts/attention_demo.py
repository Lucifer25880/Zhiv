"""运行小型多头注意力实验，比较不同头数和因果掩码。"""

import numpy as np
from numpy.typing import NDArray


def attention(
    q: NDArray[np.float64], k: NDArray[np.float64], v: NDArray[np.float64], *, causal: bool
) -> tuple[NDArray[np.float64], NDArray[np.float64]]:
    scores = q @ k.swapaxes(-1, -2) / np.sqrt(q.shape[-1])
    if causal:
        mask = np.triu(np.ones(scores.shape[-2:], dtype=bool), k=1)
        scores = np.where(mask, -np.inf, scores)
    weights = np.exp(scores - scores.max(axis=-1, keepdims=True))
    weights /= weights.sum(axis=-1, keepdims=True)
    return weights @ v, weights


def main() -> None:
    rng = np.random.default_rng(0)
    n, width = 6, 12
    x = rng.normal(size=(n, width))
    wq, wk, wv, wo = (rng.normal(size=(width, width)) * 0.2 for _ in range(4))

    for heads in (1, 3, 12):
        q, k, v = (
            projected.reshape(n, heads, width // heads).transpose(1, 0, 2)
            for projected in (x @ wq, x @ wk, x @ wv)
        )
        mixed, weights = attention(q, k, v, causal=True)
        output = mixed.transpose(1, 0, 2).reshape(n, width) @ wo
        _, unmasked = attention(q, k, v, causal=False)
        assert weights.shape == (heads, n, n)
        assert np.allclose(weights.sum(axis=-1), 1)
        assert np.count_nonzero(np.triu(weights, k=1)) == 0
        assert np.isfinite(output).all()
        print(f"heads={heads}, weights={weights.shape}, output={output.shape}")
        print("masked first row:", weights[0, 0])
        print("unmasked first row:", unmasked[0, 0].round(4))
        print(f"output range: [{output.min():.4f}, {output.max():.4f}]")


if __name__ == "__main__":
    main()
