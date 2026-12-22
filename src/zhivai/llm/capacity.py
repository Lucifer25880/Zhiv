"""估算标准注意力模型的 KV Cache 和单卡理论并发容量。"""

from dataclasses import dataclass
from math import isfinite

GIB = 1024**3


def kv_cache_bytes(
    layers: int, kv_heads: int, d_head: int, seq_len: int, batch: int = 1, bytes_per: int = 2
) -> int:
    if min(layers, kv_heads, d_head, seq_len, batch, bytes_per) <= 0:
        raise ValueError("模型维度、序列长度、批大小与元素字节数必须为正数")
    return 2 * layers * kv_heads * d_head * seq_len * batch * bytes_per


def kv_cache_gib(
    layers: int, kv_heads: int, d_head: int, seq_len: int, batch: int = 1, bytes_per: int = 2
) -> float:
    return kv_cache_bytes(layers, kv_heads, d_head, seq_len, batch, bytes_per) / GIB


@dataclass(frozen=True, slots=True)
class ModelProfile:
    name: str
    layers: int
    kv_heads: int
    d_head: int
    weight_gib: float
    window: int
    bytes_per: int = 2

    def __post_init__(self) -> None:
        if min(self.layers, self.kv_heads, self.d_head, self.window, self.bytes_per) <= 0:
            raise ValueError("模型维度、窗口与元素字节数必须为正数")
        if not isfinite(self.weight_gib) or self.weight_gib < 0:
            raise ValueError("权重显存必须为有限的非负数")

    @property
    def cache_bytes_per_token(self) -> int:
        return kv_cache_bytes(self.layers, self.kv_heads, self.d_head, 1, bytes_per=self.bytes_per)

    def max_concurrency(self, gpu_gib: float, seq_len: int, headroom: float = 0.9) -> int:
        """按指定长度估算理论容量，序列长度包括输入与预留输出。"""
        if not isfinite(gpu_gib) or gpu_gib <= 0:
            raise ValueError("GPU 显存必须为有限的正数")
        if not 0 < headroom <= 1:
            raise ValueError("headroom 必须在 (0, 1] 内")
        if not 0 < seq_len <= self.window:
            raise ValueError("序列长度必须在模型窗口内")
        available_bytes = max(0, int((gpu_gib * headroom - self.weight_gib) * GIB))
        return available_bytes // (self.cache_bytes_per_token * seq_len)
