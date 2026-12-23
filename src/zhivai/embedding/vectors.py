"""向量运算及输入约束。"""

from collections.abc import Sequence
from math import dist, fsum, hypot, isfinite

Vector = tuple[float, ...]


def normalize(values: Sequence[float]) -> Vector:
    if not values or not all(isfinite(value) for value in values):
        raise ValueError("向量必须非空且元素有限")
    scale = max(abs(value) for value in values)
    if scale == 0:
        raise ValueError("零向量无法归一化")
    scaled = tuple(value / scale for value in values)
    norm = hypot(*scaled)
    return tuple(value / norm for value in scaled)


def _validate_pair(left: Sequence[float], right: Sequence[float]) -> None:
    if not left or len(left) != len(right) or not all(isfinite(value) for value in (*left, *right)):
        raise ValueError("向量必须维度相同、非空且元素有限")


def dot(left: Sequence[float], right: Sequence[float]) -> float:
    _validate_pair(left, right)
    return fsum(a * b for a, b in zip(left, right, strict=True))


def cosine(left: Sequence[float], right: Sequence[float]) -> float:
    return max(-1.0, min(1.0, dot(normalize(left), normalize(right))))


def euclidean(left: Sequence[float], right: Sequence[float]) -> float:
    _validate_pair(left, right)
    return dist(left, right)
