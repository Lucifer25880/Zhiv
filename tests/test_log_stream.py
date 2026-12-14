from collections.abc import Iterator
from pathlib import Path
from unittest.mock import patch

import pytest

from zhivai.core.resources import read_first_line, temp_workdir
from zhivai.services.log_stream import count_by_level, read_csv_batches, read_jsonl


def test_jsonl_skips_bad_rows_with_line_numbers(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    path = tmp_path / "alarms.jsonl"
    path.write_text(
        '\n{"device_id":"edge-1","level":"critical"}\n{bad json}\n'
        '{"device_id":"edge-1","level":"bad level"}\n'
        '{"device_id":"edge-2","level":"warning"}\n'
        '{"device_id":"edge-1","level":"critical"}\n',
        encoding="utf-8-sig",
    )

    assert count_by_level(path) == {"critical": 2, "warning": 1}
    assert len(caplog.messages) == 2
    assert "第 3 行" in caplog.messages[0]
    assert "第 4 行" in caplog.messages[1]


def test_jsonl_closes_on_early_exit(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    path = tmp_path / "alarms.jsonl"
    path.write_text('{"device_id":"edge-1","level":"info"}\n{bad json}\n', encoding="utf-8")

    with path.open(encoding="utf-8") as handle:
        with patch.object(Path, "open", return_value=handle), read_jsonl(path) as records:
            assert isinstance(records, Iterator)
            assert next(records).level == "info"
        assert handle.closed
        assert list(records) == []

    assert not caplog.messages


@pytest.mark.parametrize("linebreak", ["\n", "\r\n"])
def test_csv_preserves_multiline_fields_and_partial_batch(tmp_path: Path, linebreak: str) -> None:
    path = tmp_path / "alarms.csv"
    content = (
        'ts,level,device_id,message\n1.0,info,edge-1,"first\nsecond"\n'
        "2.0,critical,edge-2,overheat\n3.0,bad,edge-3,invalid\n4.0,warning,edge-4,end\n"
    )
    path.write_text(content.replace("\n", linebreak), encoding="utf-8", newline="")

    with read_csv_batches(path, 2) as batches:
        first = next(batches)
        last = next(batches)
        assert list(batches) == []

    assert [row.device_id for row in first] == ["edge-1", "edge-2"]
    assert first[0].message == f"first{linebreak}second"
    assert [row.device_id for row in last] == ["edge-4"]
    assert count_by_level(path) == {"info": 1, "critical": 1, "warning": 1}


def test_exit_stack_closes_first_file_when_second_is_missing(tmp_path: Path) -> None:
    first = tmp_path / "first.log"
    first.write_text("first\n", encoding="utf-8")
    missing = tmp_path / "missing.log"
    third = tmp_path / "third.log"

    with first.open(encoding="utf-8") as handle:
        with patch.object(Path, "open", side_effect=[handle, FileNotFoundError(missing)]) as open_path:
            with pytest.raises(FileNotFoundError):
                read_first_line([first, missing, third])
        assert handle.closed
        assert open_path.call_count == 2


def test_temp_workdir_removes_nested_files_on_error() -> None:
    with pytest.raises(RuntimeError, match="stop"), temp_workdir() as directory:
        folder = directory / "logs"
        folder.mkdir()
        (folder / "alarms.jsonl").write_text("{}", encoding="utf-8")
        raise RuntimeError("stop")

    assert not directory.exists()
