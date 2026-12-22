"""使用固定 logits 比较温度与 nucleus sampling 的候选集合。"""

import numpy as np


def main() -> None:
    logits = np.array([3.2, 2.4, 1.5, 0.8, 0.2, -1.0])
    for temperature in (0.0, 0.7, 1.3):
        if temperature == 0:
            print("temperature=0, greedy token:", int(logits.argmax()))
            continue
        scaled = (logits - logits.max()) / temperature
        probabilities = np.exp(scaled)
        probabilities /= probabilities.sum()
        print(f"temperature={temperature}: {probabilities.round(4)}")
        order = np.argsort(-probabilities)
        cumulative = np.cumsum(probabilities[order])
        for top_p in (1.0, 0.9, 0.5):
            count = min(len(order), int(np.searchsorted(cumulative, top_p)) + 1)
            candidates = order[:count]
            weights = probabilities[candidates] / probabilities[candidates].sum()
            draws = np.random.default_rng(42).choice(candidates, p=weights, size=5)
            print(f"  top_p={top_p}: candidates={count}, samples={draws.tolist()}")


if __name__ == "__main__":
    main()
