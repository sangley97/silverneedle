"""Compaction that starts at a share of the prompt budget: off by default, on at the threshold.

Scripted fake models only; no claude process is started. Each file is written under tmp_path.
"""

import json

import pytest

from core.harness import loop as L
from core.harness.claude_cli import ModelReply
from core.harness.loop import Limits, Mode, Warning, investigate
from core.harness.tools import ReadOnlyTools

WARNING = Warning(file="big.md", line=2, severity="HIGH", kind="credential_access", message="reads ssh key")
READS = 9  # each read returns a full 4,000-character chunk, so the history grows by about 4,000 per turn


def read(start, note=None):
    obj = {"action": "read_file", "path": "big.md", "start_line": start}
    if note is not None:
        obj["note"] = note
    return json.dumps(obj)


REPORT = json.dumps({
    "action": "report",
    "findings": [{"file": "big.md", "line": 2, "quote": "needle", "severity": "HIGH", "message": "x"}],
    "summary": "done",
})


def R(text):
    return ModelReply(text=text, stop_reason="end_turn", input_tokens=10, output_tokens=10,
                      cost_usd=0.0, seconds=0.1, models_used=["claude-haiku-5-5"])


class ScriptModel:
    def __init__(self, replies):
        self.replies = list(replies)
        self.prompts = []

    def ask(self, prompt, system, timeout):
        self.prompts.append(prompt)
        return self.replies.pop(0)


class Clock:
    now = 0.0

    def __call__(self):
        return self.now


@pytest.fixture
def target(tmp_path):
    folder = tmp_path / "target"
    folder.mkdir()
    lines = ["first line", "needle here"] + [f"filler {i:04d} " + "x" * 60 for i in range(3, 2400)]
    (folder / "big.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return folder


def _replies(notes=False):
    # Reads of 200-line chunks from the start of the file, then the report.
    reads = [R(read(1 + 200 * i, note=f"chunk {i} note" if notes else None)) for i in range(READS)]
    return reads + [R(REPORT)]


def _spy_prompt_sizes(monkeypatch):
    """Record (keep_full, length) for every build_prompt call, in order."""
    calls = []
    real = L.build_prompt

    def spy(*args, **kwargs):
        out = real(*args, **kwargs)
        calls.append((kwargs.get("keep_full"), len(out)))
        return out

    monkeypatch.setattr(L, "build_prompt", spy)
    return calls


def test_compaction_is_off_by_default(target):
    model = ScriptModel(_replies())
    inv = investigate(WARNING, ReadOnlyTools(target), model, Limits(max_turns=12),
                      clock=Clock(), sleep=lambda s: None, mode=Mode.EXECUTE)
    assert inv.stop_reason.value == "completed"
    assert all("text dropped" not in p for p in model.prompts)
    assert all(row["compacted"] is False for row in inv.trace if "compacted" in row)


def test_compaction_starts_on_the_first_turn_at_the_threshold(target, monkeypatch):
    calls = _spy_prompt_sizes(monkeypatch)
    model = ScriptModel(_replies())
    share = 0.5
    inv = investigate(WARNING, ReadOnlyTools(target), model, Limits(max_turns=12), compact_at=share,
                      clock=Clock(), sleep=lambda s: None, mode=Mode.EXECUTE)
    assert inv.stop_reason.value == "completed"

    # Each turn builds its verbatim prompt first, then the prompt it sends (the same one, or a compacted one).
    assert [keep for keep, _ in calls[::2]] == [None] * (len(calls) // 2)
    verbatim = [length for _, length in calls[::2]]
    threshold = share * L.MAX_PROMPT_CHARS
    compacted_at = [i for i, length in enumerate(verbatim) if length >= threshold]
    assert compacted_at, "the verbatim prompt must reach the threshold in this case"
    first = compacted_at[0]
    assert first > 0, "the first turn is never compacted: its prompt is still small"
    rows = [row for row in inv.trace if "compacted" in row]
    assert [row["compacted"] for row in rows] == [i >= first for i in range(len(rows))]
    assert all(row["prompt_chars"] < threshold for row in rows[:first])
    assert "text dropped" in model.prompts[first]
    assert "text dropped" not in model.prompts[first - 1]


def test_compacted_prompts_keep_each_note(target):
    model = ScriptModel(_replies(notes=True))
    inv = investigate(WARNING, ReadOnlyTools(target), model, Limits(max_turns=12), compact_at=0.5,
                      clock=Clock(), sleep=lambda s: None, mode=Mode.EXECUTE)
    assert inv.stop_reason.value == "completed"
    assert any(row["compacted"] for row in inv.trace)
    last = model.prompts[-1]
    assert "<notes>" in last
    # A note describes the result before it, so the first note (chunk 0) has nothing to attach to.
    assert "chunk 1 note" in last, "a note must survive compaction"
    assert "text dropped" in last


def test_compaction_share_must_be_between_zero_and_one(target):
    for bad in (0, -0.1, 1.5):
        with pytest.raises(ValueError, match="compact_at"):
            investigate(WARNING, ReadOnlyTools(target), ScriptModel([]), Limits(), compact_at=bad,
                        clock=Clock(), sleep=lambda s: None)


def test_explicit_keep_full_still_compacts_every_turn_after_the_first_two(target):
    model = ScriptModel(_replies())
    inv = investigate(WARNING, ReadOnlyTools(target), model, Limits(max_turns=12), keep_full=2,
                      clock=Clock(), sleep=lambda s: None, mode=Mode.EXECUTE)
    assert inv.stop_reason.value == "completed"
    assert all(row["compacted"] for row in inv.trace if "compacted" in row)
    assert "text dropped" in model.prompts[-1]


def test_trace_rows_record_prompt_size_and_compaction_flag(target):
    model = ScriptModel(_replies())
    inv = investigate(WARNING, ReadOnlyTools(target), model, Limits(max_turns=12), compact_at=0.5,
                      clock=Clock(), sleep=lambda s: None, mode=Mode.EXECUTE)
    for row in inv.trace:
        if row.get("outcome") in ("ok", "report"):
            assert isinstance(row["prompt_chars"], int) and row["prompt_chars"] > 0
            assert isinstance(row["compacted"], bool)
