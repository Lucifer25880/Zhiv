import pytest
import tiktoken

from zhivai.core import tokens
from zhivai.llm.contracts import Message


@pytest.fixture(autouse=True)
def offline_tokenizer(monkeypatch: pytest.MonkeyPatch) -> None:
    encoder = tiktoken.Encoding(
        "test-bytes",
        pat_str=r"(?s).+",
        mergeable_ranks={bytes([i]): i for i in range(256)},
        special_tokens={},
    )
    monkeypatch.setattr(tokens, "_encoding", lambda model: (encoder, model != "known"))


def test_counts_and_truncation_preserve_unicode() -> None:
    count = tokens.count_tokens("泵A", "unknown")
    assert count.tokens == 4 and count.estimated
    assert not tokens.count_tokens("泵A", "known").estimated
    assert tokens.truncate_by_tokens("泵A", 2, "known") == ""
    assert tokens.truncate_by_tokens("泵A", 3, "known") == "泵"


def test_budget_and_history_trimming_keep_recent_turn() -> None:
    history = [
        Message("user", "x" * 30),
        Message("assistant", "old"),
        Message("user", "new"),
        Message("assistant", "ok"),
    ]
    kept, report, truncated = tokens.HistoryTrimmer("known", 34).trim(
        system="S", history=history, retrieved=[], question="Q", output=5
    )
    assert truncated and kept == history[2:]
    assert report.remaining == 3 and report.estimated
    over = tokens.budget_report(
        "known", window=10, system="S", history=[], retrieved=["evidence"], question="Q", output=5
    )
    assert over.remaining is not None and over.remaining < 0
    assert over.advice == "减少检索片段"
