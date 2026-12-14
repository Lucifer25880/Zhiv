"""并发统计多份日志，队列容量限定待处理文件数。"""

import argparse
import asyncio
import json
from collections import Counter
from collections.abc import Iterable
from pathlib import Path

from zhivai.domain.alarm import AlarmSeverity
from zhivai.services.log_stream import count_by_level


async def count_files(
    paths: Iterable[Path], *, workers: int = 4, queue_size: int = 8, budget: float | None = None
) -> dict[AlarmSeverity, int]:
    if workers < 1 or queue_size < 1:
        raise ValueError("workers 和 queue_size 必须为正整数")
    queue: asyncio.Queue[Path | None] = asyncio.Queue(queue_size)
    counts: Counter[AlarmSeverity] = Counter()

    async def produce() -> None:
        for path in paths:
            await queue.put(path)
        for _ in range(workers):
            await queue.put(None)

    async def consume() -> None:
        while True:
            path = await queue.get()
            try:
                if path is None:
                    return
                counts.update(await asyncio.to_thread(count_by_level, path))
            finally:
                queue.task_done()

    # TaskGroup 传播 worker 异常并取消生产者，避免 queue.put 永久阻塞。
    async with asyncio.timeout(budget), asyncio.TaskGroup() as tasks:
        tasks.create_task(produce())
        for _ in range(workers):
            tasks.create_task(consume())
    return dict(counts)


def main() -> None:
    parser = argparse.ArgumentParser(description="使用有界队列并发统计日志文件")
    parser.add_argument("paths", type=Path, nargs="+")
    parser.add_argument("--workers", type=int, default=4)
    args = parser.parse_args()
    if args.workers < 1:
        parser.error("--workers 必须为正整数")
    counts = asyncio.run(count_files(args.paths, workers=args.workers))
    print(json.dumps(counts, sort_keys=True))


if __name__ == "__main__":
    main()
