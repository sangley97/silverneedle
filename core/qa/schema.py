"""Schema for the reply of the answerer agent (.claude/agents/answerer.md).

Same shape as the guide's reports (core/guide/schema.py), except that a point has no section. The reply has
no free-text summary: every sentence the reader sees must come with a citation, so only points and unknown
items are kept. Tool actions are the investigator's. Nothing here runs a tool.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from core.guide.schema import Citation, _citation, _object, _only, _strings, _text
from core.harness.actions import ACTION_REPORT, TOOL_ACTIONS, Action, FormatError, parse_action

MAX_POINTS = 8
MAX_CITATIONS = 3
MAX_TEXT_CHARS = 300
MAX_UNKNOWN = 5

ANSWER_EXAMPLE = (
    '{"action":"report","points":[{"text":"Skill dùng để tóm tắt văn bản.",'
    '"citations":[{"file":"SKILL.md","line":3,"quote":"Dùng để tóm tắt văn bản."}]}],"unknown":[]}'
)


@dataclass(frozen=True)
class AnswerPoint:
    text: str
    citations: tuple[Citation, ...]


@dataclass(frozen=True)
class Answer:
    points: tuple[AnswerPoint, ...]
    unknown: tuple[str, ...]


def parse_answer_reply(raw: str) -> tuple[str, Action | Answer]:
    """Return ("tool", Action) or ("report", Answer). Raises FormatError otherwise."""
    obj = _object(raw)
    if obj.get("action") in TOOL_ACTIONS:
        return "tool", parse_action(raw)
    if obj.get("action") != ACTION_REPORT:
        raise FormatError("unknown or missing action")
    _only(obj, {"action", "points", "unknown"})
    points = _points(obj.get("points"))
    unknown = _strings(obj.get("unknown", []), "unknown", MAX_UNKNOWN, MAX_TEXT_CHARS)
    return "report", Answer(points=points, unknown=unknown)


def parse_answer_lenient(raw: str) -> tuple[Answer, list[str]]:
    """Keep every point that passes the schema; report the rest. Used only after the format retries are used up."""
    obj = _object(raw)
    if obj.get("action") != ACTION_REPORT:
        raise FormatError("unknown or missing action")
    _only(obj, {"action", "points", "unknown"})
    value = obj.get("points")
    if not isinstance(value, list):
        raise FormatError("points must be a list")
    dropped: list[str] = []
    points: list[AnswerPoint] = []
    for number, item in enumerate(value[:MAX_POINTS], start=1):
        try:
            points.append(_point(item, f"points[{number - 1}]"))
        except FormatError as exc:
            dropped.append(str(exc))
    unknown = [u for u in obj.get("unknown", []) if isinstance(u, str) and 1 <= len(u) <= MAX_TEXT_CHARS]
    return Answer(points=tuple(points), unknown=tuple(unknown[:MAX_UNKNOWN])), dropped


def _points(value: Any) -> tuple[AnswerPoint, ...]:
    if not isinstance(value, list):
        raise FormatError("points must be a list")
    if len(value) > MAX_POINTS:
        raise FormatError(f"at most {MAX_POINTS} points")
    return tuple(_point(item, f"points[{number}]") for number, item in enumerate(value))


def _point(item: Any, where: str) -> AnswerPoint:
    if not isinstance(item, dict):
        raise FormatError(f"{where}: each point must be an object")
    _only(item, {"text", "citations"}, where)
    citations = item.get("citations")
    if not isinstance(citations, list) or not (1 <= len(citations) <= MAX_CITATIONS):
        raise FormatError(f"{where}.citations: needs 1 to {MAX_CITATIONS} citations; text without a source goes under unknown")
    return AnswerPoint(
        text=_text(item, "text", max_chars=MAX_TEXT_CHARS, where=where),
        citations=tuple(_citation(c, f"{where}.citations[{number}]") for number, c in enumerate(citations)),
    )
