"""文件与临时工作目录的生命周期。"""

from collections.abc import Iterable, Iterator
from contextlib import ExitStack, contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory


@contextmanager
def temp_workdir(prefix: str = "zhivai-") -> Iterator[Path]:
    with TemporaryDirectory(prefix=prefix) as directory:
        yield Path(directory)


def read_first_line(paths: Iterable[Path]) -> list[str]:
    """读取各文件首行，打开任一文件失败时关闭已经打开的文件。"""
    with ExitStack() as stack:
        handles = [stack.enter_context(path.open(encoding="utf-8")) for path in paths]
        return [handle.readline().rstrip("\r\n") for handle in handles]
