"""分页结果的类型契约。"""

from dataclasses import dataclass


@dataclass
class Paginated[T]:
    items: list[T]
    total: int
