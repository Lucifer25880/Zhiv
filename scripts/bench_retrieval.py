"""Synthetic flat/IVF recall and latency benchmark with fixed random seed."""

import argparse
import json
from pathlib import Path
from time import perf_counter

import numpy as np
from numpy.typing import NDArray

FloatArray = NDArray[np.float32]
IntArray = NDArray[np.intp]


def unit(matrix: FloatArray) -> FloatArray:
    return matrix / np.linalg.norm(matrix, axis=1, keepdims=True)


def top_k(scores: FloatArray, k: int) -> IntArray:
    count = min(k, len(scores))
    if not count:
        return np.empty(0, dtype=np.intp)
    candidates = np.argpartition(scores, -count)[-count:]
    return candidates[np.argsort(-scores[candidates])]


def train_ivf(
    vectors: FloatArray, clusters: int, rng: np.random.Generator
) -> tuple[FloatArray, list[IntArray]]:
    centers = vectors[rng.choice(len(vectors), clusters, replace=False)].copy()
    for _ in range(4):
        assignments = np.argmax(vectors @ centers.T, axis=1)
        for index in range(clusters):
            members = vectors[assignments == index]
            if len(members):
                centers[index] = members.mean(axis=0)
        centers = unit(centers)
    assignments = np.argmax(vectors @ centers.T, axis=1)
    return centers, [np.flatnonzero(assignments == index) for index in range(clusters)]


def benchmark(size: int, dims: int, queries: int, seed: int = 42) -> dict[str, object]:
    rng = np.random.default_rng(seed)
    vectors = unit(rng.standard_normal((size, dims), dtype=np.float32))
    query_vectors = unit(rng.standard_normal((queries, dims), dtype=np.float32))
    k, clusters = 10, 64
    start = perf_counter()
    centers, lists = train_ivf(vectors, clusters, rng)
    build_ms = (perf_counter() - start) * 1000
    truths = []
    flat_ms = []
    for query in query_vectors:
        start = perf_counter()
        truths.append(top_k(vectors @ query, k))
        flat_ms.append((perf_counter() - start) * 1000)
    rows = [
        {
            "index": "flat",
            "nprobe": None,
            "recall_at_10": 1.0,
            "mean_ms": float(np.mean(flat_ms)),
            "p95_ms": float(np.percentile(flat_ms, 95)),
        }
    ]
    for nprobe in (1, 8, 32, 64):
        latencies, recalls = [], []
        for query, truth in zip(query_vectors, truths, strict=True):
            start = perf_counter()
            buckets = top_k(centers @ query, nprobe)
            candidates = np.concatenate([lists[bucket] for bucket in buckets])
            hits = candidates[top_k(vectors[candidates] @ query, k)]
            latencies.append((perf_counter() - start) * 1000)
            recalls.append(len(set(hits).intersection(truth)) / len(truth))
        rows.append(
            {
                "index": "ivf",
                "nprobe": nprobe,
                "recall_at_10": float(np.mean(recalls)),
                "mean_ms": float(np.mean(latencies)),
                "p95_ms": float(np.percentile(latencies, 95)),
            }
        )
    return {
        "vectors": size,
        "dimensions": dims,
        "queries": queries,
        "seed": seed,
        "clusters": clusters,
        "ivf_build_ms": build_ms,
        "results": rows,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--size", type=int, nargs="+", default=[20_000])
    parser.add_argument("--dimensions", type=int, default=64)
    parser.add_argument("--queries", type=int, default=100)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if any(size < 64 for size in args.size) or args.dimensions < 1 or args.queries < 1:
        parser.error("size 至少为 64，dimensions 和 queries 必须为正数")
    result = {
        "data": "synthetic unit vectors",
        "runs": [benchmark(size, args.dimensions, args.queries) for size in args.size],
    }
    report = json.dumps(result, ensure_ascii=False, indent=2)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(report + "\n", encoding="utf-8")
    print(report)


if __name__ == "__main__":
    main()
