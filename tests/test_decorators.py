import asyncio
import inspect
import logging
from functools import partial
from unittest.mock import AsyncMock, patch

import pytest

from zhivai.core.retry import RetryableError, async_retry, retry
from zhivai.core.timing import async_timed, timed
from zhivai.services.tools import registry


def test_timed_preserves_signature_and_logs_an_exception(caplog: pytest.LogCaptureFixture) -> None:
    def build_prompt(device_id: str, *, top_k: int = 5) -> str:
        if top_k < 1:
            raise ValueError("invalid top_k")
        return f"{device_id}:{top_k}"

    wrapped = timed(build_prompt)
    assert wrapped.__name__ == "build_prompt"
    assert inspect.signature(wrapped) == inspect.signature(build_prompt)
    with caplog.at_level(logging.DEBUG, logger="zhivai.core.timing"):
        assert wrapped("edge-001", top_k=3) == "edge-001:3"
        with pytest.raises(ValueError, match="invalid top_k"):
            wrapped("edge-001", top_k=0)
    assert len(caplog.messages) == 2
    assert all("build_prompt" in message for message in caplog.messages)
    assert timed(partial(build_prompt, "edge-001"))() == "edge-001:5"


async def test_async_timed_preserves_coroutine_and_logs_after_await(caplog: pytest.LogCaptureFixture) -> None:
    @async_timed
    async def read_device(*, device_id: str) -> str:
        assert not caplog.messages
        await asyncio.sleep(0)
        return device_id

    assert inspect.iscoroutinefunction(read_device)
    with caplog.at_level(logging.DEBUG, logger="zhivai.core.timing"):
        assert await read_device(device_id="edge-001") == "edge-001"
    assert "read_device" in caplog.messages[0]


def test_sync_retry_recovers_from_connection_errors() -> None:
    calls = 0

    @retry(attempts=3, base_delay=0)
    def fetch(*, device_id: str) -> str:
        nonlocal calls
        calls += 1
        if calls < 3:
            raise ConnectionError("temporarily unavailable")
        return device_id

    assert fetch(device_id="edge-001") == "edge-001"
    assert calls == 3


async def test_async_retry_recovers_from_a_transient_failure() -> None:
    pages: list[int] = []

    @async_retry(attempts=2, base_delay=0)
    async def fetch(page: int) -> str:
        pages.append(page)
        if len(pages) == 1:
            raise RetryableError("temporarily unavailable")
        return f"page-{page}"

    assert await fetch(3) == "page-3"
    assert pages == [3, 3]


async def test_async_retry_caps_jitter_and_raises_original_error() -> None:
    error = RetryableError("read failed")
    attempts = 0

    @async_retry(attempts=4, base_delay=0.2, max_delay=0.5)
    async def fetch(page: int) -> int:
        nonlocal attempts
        attempts += 1
        raise error

    with (
        patch("zhivai.core.retry.uniform", side_effect=lambda _low, high: high),
        patch("zhivai.core.retry.asyncio.sleep", new_callable=AsyncMock) as sleep_mock,
        pytest.raises(RetryableError) as raised,
    ):
        await fetch(3)

    assert raised.value is error
    assert attempts == 4
    assert [call.args[0] for call in sleep_mock.await_args_list] == [pytest.approx(0.3), 0.5, 0.5]


@pytest.mark.parametrize("error", [ValueError("invalid"), asyncio.CancelledError()])
async def test_async_retry_leaves_business_errors_and_cancellation_alone(error: BaseException) -> None:
    calls = 0

    @async_retry(base_delay=0)
    async def fetch() -> None:
        nonlocal calls
        calls += 1
        raise error

    with pytest.raises(type(error)):
        await fetch()
    assert calls == 1


async def test_async_retry_skips_wait_beyond_budget() -> None:
    error = RetryableError("unavailable")

    @async_retry(base_delay=1, budget=0.01)
    async def fetch() -> None:
        raise error

    with (
        patch("zhivai.core.retry.asyncio.sleep", new_callable=AsyncMock) as sleep_mock,
        pytest.raises(RetryableError) as raised,
    ):
        await fetch()
    assert raised.value is error
    sleep_mock.assert_not_awaited()


async def test_async_retry_budget_stops_a_pending_call() -> None:
    @async_retry(budget=0.01)
    async def fetch() -> None:
        try:
            await asyncio.wait_for(asyncio.Event().wait(), timeout=0.5)
        except TimeoutError as exc:
            raise AssertionError("retry budget did not cancel the pending call") from exc

    with pytest.raises(TimeoutError):
        await fetch()


def test_register_tool_preserves_class_and_rejects_duplicate(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(registry, "TOOLS", {})

    @registry.register_tool("devices")
    class Devices:
        pass

    @registry.register_tool("alarms")
    class Alarms:
        pass

    assert registry.TOOLS == {"devices": Devices, "alarms": Alarms}
    with pytest.raises(ValueError, match="devices"):
        registry.register_tool("devices")(Alarms)
    assert registry.TOOLS["devices"] is Devices
