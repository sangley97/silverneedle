"""Eval cases for the guide failure classes seen in real runs (docs/checkpoints/A08.md).

One class, one case. Classes 1 and 2 read replies the model actually wrote, taken from traces under
docs/checkpoints/logs/. Classes 3 and 4 use a citation built by hand on the c04 fixture; they are not
model replies. Each case runs the same parser or gate the guide runs, offline, with no model call, so it
runs in `python -m pytest` and does not need the claude CLI.
"""

import json
from pathlib import Path

import pytest

from core.guide.run import draft_gate
from core.guide.schema import Citation, Draft, FormatError, Point, parse_draft_reply, parse_review_reply
from core.harness.tools import ReadOnlyTools

ROOT = Path(__file__).resolve().parents[2]
LOGS = ROOT / "docs" / "checkpoints" / "logs"


def _rejected(trace: str, agent: str, turn: int) -> dict:
    """The trace row of one rejected reply: the detail the guide gave, and the raw reply text."""
    for line in (LOGS / trace).read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        if row["agent"]["name"] != agent:
            continue
        for step in row["steps"]:
            if step["turn"] == turn and step.get("outcome") == "rejected":
                return step
    raise AssertionError(f"no rejected {agent} reply at turn {turn} in {trace}")


"""Eval cases for the guide failure classes seen in real runs (docs/checkpoints/A08.md).

One class, one case. Each case takes its reply from one trace under docs/checkpoints/logs/: the reply
the model actually wrote, and the detail the guide gave for it. The case runs the same parser or gate
the guide runs, offline, with no model call, so it runs in `python -m pytest` and does not need the
claude CLI. Classes 3 and 4 use a citation built by hand on the c04 fixture; they are not model replies.
"""

import json
from pathlib import Path

import pytest

from core.guide.run import draft_gate
from core.guide.schema import Citation, Draft, FormatError, Point, parse_draft_reply, parse_review_reply
from core.harness.tools import ReadOnlyTools

ROOT = Path(__file__).resolve().parents[2]
LOGS = ROOT / "docs" / "checkpoints" / "logs"


def _rejected(trace: str, agent: str, turn: int) -> dict:
    """The trace row of one rejected reply: the detail the guide gave, and the raw reply text."""
    for line in (LOGS / trace).read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        if row["agent"]["name"] != agent:
            continue
        for step in row["steps"]:
            if step["turn"] == turn and step.get("outcome") == "rejected":
                return step
    raise AssertionError(f"no rejected {agent} reply at turn {turn} in {trace}")


# Class 1: citation with the point's own keys. The writer puts "section" inside a citation, as a second point.
# Case: M02-rejected-diag1-trace.jsonl, guide-writer, turn 4. The gate's detail in that trace is the wording
# from before the rule sentence was added; the current parser must still refuse the same reply and say both.
def test_citation_with_point_keys_is_refused_and_says_where_they_belong():
    row = _rejected("M02-rejected-diag1-trace.jsonl", "guide-writer", 4)
    assert row["detail"] == "points[3].citations[1]: unexpected keys: ['section']"
    with pytest.raises(FormatError) as info:
        parse_draft_reply(row["reply"])
    message = str(info.value)
    assert message.startswith("points[3].citations[1]: unexpected keys: ['section']")
    assert "a citation has only file, line and quote, and section and text belong to the point" in message


# Class 2: reviewer reply that is not one JSON object. The reviewer wrote a tool action and then extra text.
# Case: M02-rejected-fix1-c04-3-trace.jsonl, reviewer, turn 2.
def test_reviewer_reply_with_text_after_the_json_is_refused_as_not_json():
    row = _rejected("M02-rejected-fix1-c04-3-trace.jsonl", "reviewer", 2)
    assert row["detail"] == "reply is not valid JSON"
    assert '"action":"read_file"' in row["reply"]
    with pytest.raises(FormatError, match="reply is not valid JSON"):
        parse_review_reply(row["reply"])


# Classes 3 and 4: citation quote checks. The M02 batch on 10 skills hit one of each (docs/checkpoints/M02.md),
# but its traces are not in the repo. These cases rebuild the same mistake on the c04 fixture, with no model call,
# and assert the gate's message for it. They are rebuilt, not copied from a trace.
SKILL_ROOT = ROOT / "evals" / "fixtures" / "skills" / "c04-csv-summary"


def _gate_problem(file: str, line: int, quote: str) -> str | None:
    draft = Draft(
        summary="x",
        points=(Point(section="what", text="Skill tóm tắt file CSV.",
                      citations=(Citation(file=file, line=line, quote=quote),)),),
        unknown=(),
    )
    return draft_gate(ReadOnlyTools(SKILL_ROOT))(draft)


def test_quote_on_the_wrong_line_is_sent_back_and_names_the_right_line():
    problem = _gate_problem("SKILL.md", 5, "Summarizes a local CSV file: row count and column names.")
    assert problem == "the quote is on line 3 of SKILL.md, not line 5"


def test_quote_that_is_not_in_the_file_is_sent_back():
    problem = _gate_problem("SKILL.md", 3, "Lệnh này không có trong file")
    assert problem == "the quote was not found in SKILL.md"
