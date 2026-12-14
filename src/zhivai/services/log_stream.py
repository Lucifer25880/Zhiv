"""逐条解析设备日志，并按批次交给调用方。"""

import argparse
import csv
import json
import logging
from collections import Counter
from collections.abc import Generator, Iterator
from contextlib import closing, contextmanager
from itertools import batched
from pathlib import Path

from pydantic import BaseModel, Field, ValidationError

from zhivai.core.timing import timed
from zhivai.domain.alarm import AlarmSeverity

logger = logging.getLogger(__name__)


class LogRecord(BaseModel, frozen=True):
    ts: float = Field(default=0.0, allow_inf_nan=False)
    level: AlarmSeverity
    device_id: str = Field(min_length=1)
    message: str = ""


def _jsonl_records(lines: Iterator[str]) -> Generator[LogRecord, None, None]:
    for lineno, line in enumerate(lines, start=1):
        if not line.strip():
            continue
        try:
            record = LogRecord.model_validate_json(line)
        except ValidationError:
            logger.warning("跳过 JSONL 第 %d 行：JSON 或日志字段无效", lineno)
            continue
        yield record


@contextmanager
def read_jsonl(path: Path) -> Iterator[Iterator[LogRecord]]:
    """打开 UTF-8 JSONL。迭代器在 with 块内逐行读取。"""
    with path.open(encoding="utf-8-sig") as file, closing(_jsonl_records(file)) as records:
        yield records


def _csv_records(lines: Iterator[str]) -> Generator[LogRecord, None, None]:
    reader = csv.DictReader(lines, strict=True)
    columns = reader.fieldnames
    if columns is None:
        return
    if not {"level", "device_id"}.issubset(columns) or len(set(columns)) != len(columns):
        raise ValueError("CSV 表头必须包含 level、device_id，且列名不能重复")

    for row in reader:
        try:
            if None not in row and None not in row.values():
                yield LogRecord.model_validate(row)
                continue
        except ValidationError:
            pass
        logger.warning("跳过 CSV 第 %d 行结束的记录：列数或日志字段无效", reader.line_num)


@contextmanager
def read_csv_batches(path: Path, size: int) -> Iterator[Iterator[tuple[LogRecord, ...]]]:
    """按批读取 UTF-8 CSV，保留不足一批的尾部记录。"""
    with path.open(encoding="utf-8-sig", newline="") as file, closing(_csv_records(file)) as records:
        yield batched(records, size)


@timed
def count_by_level(path: Path) -> dict[AlarmSeverity, int]:
    if path.suffix.lower() == ".csv":
        with read_csv_batches(path, 100) as batches:
            return dict(Counter(record.level for batch in batches for record in batch))
    with read_jsonl(path) as records:
        return dict(Counter(record.level for record in records))


def main() -> None:
    parser = argparse.ArgumentParser(description="流式统计 JSONL 或 CSV 日志的告警级别")
    parser.add_argument("path", type=Path, help="UTF-8 日志文件")
    args = parser.parse_args()
    try:
        counts = count_by_level(args.path)
    except (OSError, ValueError, csv.Error) as exc:
        parser.exit(1, f"读取日志失败：{exc}\n")
    print(json.dumps(counts, sort_keys=True))


if __name__ == "__main__":
    main()
