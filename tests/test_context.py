import pytest
import tiktoken

from zhivai.core import tokens
from zhivai.llm.context import ContextBuilder, Evidence
from zhivai.llm.contracts import Message


@pytest.fixture(autouse=True)
def offline_tokenizer(monkeypatch: pytest.MonkeyPatch) -> None:
    encoder = tiktoken.Encoding(
        "test-bytes",
        pat_str=r"(?s).+",
        mergeable_ranks={bytes([i]): i for i in range(256)},
        special_tokens={},
    )
    monkeypatch.setattr(tokens, "_encoding", lambda _model: (encoder, True))


def test_context_prioritizes_evidence_and_skips_oversize() -> None:
    items = [
        Evidence("low", "small", 0.1),
        Evidence("large", "x" * 1000, 0.9),
        Evidence("high", "useful", 0.8),
    ]
    built = ContextBuilder("model", 150, max_evidence=1).build(
        system="S", question="Q", output=10, evidence=items
    )
    assert built.kept == ("high",) and built.dropped == ("low", "large")
    assert built.messages[0] == Message("system", "S")
    assert "[1]" in built.messages[1].content and '"source_id": "high"' in built.messages[1].content
    assert built.messages[-1] == Message("user", "Q")
    assert built.budget.remaining is not None and built.budget.remaining >= 0
    larger = ContextBuilder("model", 2000).build(system="S", question="another", output=10, evidence=items)
    assert larger.kept == ("large", "high", "low")
    assert built.prefix_key == larger.prefix_key


def test_history_is_limited_to_recent_turns_and_summary_retained() -> None:
    history = [
        Message("user", "old"),
        Message("assistant", "old answer"),
        Message("user", "new"),
        Message("assistant", "new answer"),
    ]
    context = ContextBuilder("model", 500, keep_turns=1).build(
        system="S", question="Q", output=10, history=history, summary="prior conclusion"
    )
    assert context.history_dropped == 2
    assert "prior conclusion" in context.messages[1].content
    assert context.messages[2:4] == tuple(history[2:])


def test_deep_read_requires_known_window_and_all_documents_to_fit() -> None:
    evidence = [Evidence("a", "a" * 100), Evidence("b", "b" * 100)]
    with pytest.raises(ValueError, match="窗口"):
        ContextBuilder("model", None).build(
            system="S", question="Q", output=10, evidence=evidence, deep_read=True
        )
    with pytest.raises(ValueError, match="超出"):
        ContextBuilder("model", 180).build(
            system="S", question="Q", output=10, evidence=evidence, deep_read=True
        )
    result = ContextBuilder("model", 1000, max_evidence=1).build(
        system="S", question="Q", output=10, evidence=evidence, deep_read=True
    )
    assert result.kept == ("a", "b") and not result.dropped
