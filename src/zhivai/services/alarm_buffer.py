"""在上下文中收集一批告警。"""

from types import TracebackType

from zhivai.schemas.alarm import Alarm


class AlarmBuffer:
    """成功退出上下文时保存一批告警，异常退出时保留上次成功的结果。"""

    def __init__(self) -> None:
        self.alarms: tuple[Alarm, ...] = ()
        self._pending: list[Alarm] | None = None

    def __enter__(self) -> list[Alarm]:
        if self._pending is not None:
            raise RuntimeError("告警缓冲区已打开")
        pending: list[Alarm] = []
        self._pending = pending
        return pending

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        if exc_type is None and self._pending is not None:
            self.alarms = tuple(self._pending)
        self._pending = None
