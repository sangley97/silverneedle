"""Schema for the replies of the guide-writer and reviewer agents.

Each reply is one JSON object. Tool actions (list_files, read_file, grep) are the same as
the investigator's and are parsed by core.harness.actions. A report is checked here: keys,
types and size limits. Nothing here runs a tool or decides what the guide says.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from core.harness.actions import ACTION_REPORT, TOOL_ACTIONS, Action, FormatError, parse_action

SECTIONS = ("what", "when", "start", "features", "cautions")
SECTION_TITLES = {
    "what": "Dùng để làm gì",
    "when": "Khi nào nên dùng",
    "start": "Cách bắt đầu",
    "features": "Tính năng đặc biệt",
    "cautions": "Giới hạn và lưu ý",
}

# A complete, valid reply. Sent back to the model after a rejected reply, so it can copy the shape.
DRAFT_EXAMPLE = (
    '{"action":"report","summary":"Skill tóm tắt văn bản.","points":[{"section":"what",'
    '"text":"Skill dùng để tóm tắt văn bản.","citations":[{"file":"SKILL.md","line":3,'
    '"quote":"Dùng để tóm tắt văn bản."}]}],"unknown":["Không rõ cách cài đặt."]}'
)
REVIEW_EXAMPLE = (
    '{"action":"report","summary":"Ý được hỗ trợ.","verdicts":[{"index":1,"supported":true,'
    '"reason":"đúng dòng"}]}'
)

MAX_POINTS = 25
MAX_CITATIONS = 3
MAX_TEXT_CHARS = 300
MAX_UNKNOWN = 10
MAX_QUOTE_CHARS = 200
MAX_SUMMARY_CHARS = 400
MAX_REASON_CHARS = 200
MAX_PATH_CHARS = 300


@dataclass(frozen=True)
class Citation:
    file: str
    line: int
    quote: str  # copied from that line; the gate checks it against the file


@dataclass(frozen=True)
class Point:
    section: str
    text: str
    citations: tuple[Citation, ...]


@dataclass(frozen=True)
class Draft:
    summary: str
    points: tuple[Point, ...]
    unknown: tuple[str, ...]


@dataclass(frozen=True)
class Verdict:
    index: int  # 1-based position of the point in the draft
    supported: bool
    reason: str


@dataclass(frozen=True)
class Review:
    summary: str
    verdicts: tuple[Verdict, ...]


def parse_draft_reply(raw: str) -> tuple[str, Action | Draft]:
    """Return ("tool", Action) or ("report", Draft). Raises FormatError otherwise."""
    obj = _object(raw)
    if obj.get("action") in TOOL_ACTIONS:
        return "tool", parse_action(raw)
    if obj.get("action") != ACTION_REPORT:
        raise FormatError("unknown or missing action")
    _only(obj, {"action", "summary", "points", "unknown"})
    summary = _text(obj, "summary", max_chars=MAX_SUMMARY_CHARS, min_chars=0)
    points = _points(obj.get("points"))
    unknown = _strings(obj.get("unknown", []), "unknown", MAX_UNKNOWN, MAX_TEXT_CHARS)
    return "report", Draft(summary=summary, points=points, unknown=unknown)


def parse_draft_lenient(raw: str) -> tuple[Draft, list[str]]:
    """Keep every point that passes the schema, and report the rest as (location and reason) strings.

    Used only after the format retries are used up, when the reply is still one complete JSON object.
    The top level must be valid: a bad summary or a bad action still raises FormatError.
    """
    obj = _object(raw)
    if obj.get("action") != ACTION_REPORT:
        raise FormatError("unknown or missing action")
    _only(obj, {"action", "summary", "points", "unknown"})
    summary = _text(obj, "summary", max_chars=MAX_SUMMARY_CHARS, min_chars=0)
    value = obj.get("points")
    if not isinstance(value, list):
        raise FormatError("points must be a list")
    dropped: list[str] = []
    points: list[Point] = []
    for number, item in enumerate(value, start=1):
        if number > MAX_POINTS:
            dropped.append(f"points[{number - 1}]: more than {MAX_POINTS} points")
            continue
        try:
            points.append(_point(item, f"points[{number - 1}]"))
        except FormatError as exc:
            dropped.append(str(exc))
    unknown: list[str] = []
    raw_unknown = obj.get("unknown", [])
    if not isinstance(raw_unknown, list):
        dropped.append("unknown: must be a list")
        raw_unknown = []
    for number, item in enumerate(raw_unknown[:MAX_UNKNOWN], start=1):
        if isinstance(item, str) and 1 <= len(item) <= MAX_TEXT_CHARS:
            unknown.append(item)
        else:
            dropped.append(f"unknown[{number - 1}]: must be a string of 1 to {MAX_TEXT_CHARS} characters")
    return Draft(summary=summary, points=tuple(points), unknown=tuple(unknown)), dropped


def parse_review_reply(raw: str) -> tuple[str, Action | Review]:
    obj = _object(raw)
    if obj.get("action") in TOOL_ACTIONS:
        return "tool", parse_action(raw)
    if obj.get("action") != ACTION_REPORT:
        raise FormatError("unknown or missing action")
    _only(obj, {"action", "summary", "verdicts"})
    summary = _text(obj, "summary", max_chars=MAX_SUMMARY_CHARS, min_chars=0)
    verdicts = _verdicts(obj.get("verdicts"))
    return "report", Review(summary=summary, verdicts=verdicts)


def _object(raw: str) -> dict[str, Any]:
    try:
        obj = json.loads(raw.strip())
    except ValueError as exc:
        raise FormatError("reply is not valid JSON") from exc
    if not isinstance(obj, dict):
        raise FormatError("reply must be one JSON object")
    return obj


def _points(value: Any) -> tuple[Point, ...]:
    if not isinstance(value, list):
        raise FormatError("points must be a list")
    if len(value) > MAX_POINTS:
        raise FormatError(f"at most {MAX_POINTS} points")
    return tuple(_point(item, f"points[{number}]") for number, item in enumerate(value))


def _point(item: Any, where: str) -> Point:
    """One point. Errors name the place in the reply, e.g. 'points[3].citations[1]: unexpected keys: [...]'."""
    if not isinstance(item, dict):
        raise FormatError(f"{where}: each point must be an object")
    _only(item, {"section", "text", "citations"}, where)
    section = item.get("section")
    if section not in SECTIONS:
        raise FormatError(f"{where}.section: must be one of {', '.join(SECTIONS)}")
    citations = item.get("citations")
    if not isinstance(citations, list) or not (1 <= len(citations) <= MAX_CITATIONS):
        raise FormatError(f"{where}.citations: needs 1 to {MAX_CITATIONS} citations; unsupported text goes under unknown")
    return Point(
        section=section,
        text=_text(item, "text", max_chars=MAX_TEXT_CHARS, where=where),
        citations=tuple(_citation(c, f"{where}.citations[{number}]") for number, c in enumerate(citations)),
    )


def _citation(item: Any, where: str) -> Citation:
    if not isinstance(item, dict):
        raise FormatError(f"{where}: each citation must be an object")
    extra = set(item) - {"file", "line", "quote"}
    if extra:
        # The point's own keys (section, text) often end up inside a citation; say where they belong.
        raise FormatError(f"{where}: unexpected keys: {sorted(extra)}; a citation has only file, line and quote, "
                          "and section and text belong to the point")
    line = item.get("line")
    if not isinstance(line, int) or isinstance(line, bool) or line < 1:
        raise FormatError(f"{where}.line: must be a positive integer")
    return Citation(
        file=_text(item, "file", max_chars=MAX_PATH_CHARS, where=where),
        line=line,
        quote=_text(item, "quote", max_chars=MAX_QUOTE_CHARS, where=where),
    )


def _verdicts(value: Any) -> tuple[Verdict, ...]:
    if not isinstance(value, list):
        raise FormatError("verdicts must be a list")
    if len(value) > MAX_POINTS:
        raise FormatError(f"at most {MAX_POINTS} verdicts")
    out: list[Verdict] = []
    for item in value:
        if not isinstance(item, dict):
            raise FormatError("each verdict must be an object")
        _only(item, {"index", "supported", "reason"})
        index = item.get("index")
        if not isinstance(index, int) or isinstance(index, bool) or index < 1:
            raise FormatError("index must be a positive integer")
        supported = item.get("supported")
        if not isinstance(supported, bool):
            raise FormatError("supported must be true or false")
        reason = _text(item, "reason", max_chars=MAX_REASON_CHARS, min_chars=0) if "reason" in item else ""
        out.append(Verdict(index=index, supported=supported, reason=reason))
    return tuple(out)


def _strings(value: Any, key: str, max_items: int, max_chars: int) -> tuple[str, ...]:
    if not isinstance(value, list):
        raise FormatError(f"{key} must be a list")
    if len(value) > max_items:
        raise FormatError(f"at most {max_items} items in {key}")
    out = []
    for item in value:
        if not isinstance(item, str) or not (1 <= len(item) <= max_chars):
            raise FormatError(f"each item in {key} must be a string of 1 to {max_chars} characters")
        out.append(item)
    return tuple(out)


def _only(obj: dict[str, Any], allowed: set[str], where: str = "") -> None:
    extra = set(obj) - allowed
    if extra:
        prefix = f"{where}: " if where else ""
        raise FormatError(f"{prefix}unexpected keys: {sorted(extra)}")


def _text(obj: dict[str, Any], key: str, *, max_chars: int, min_chars: int = 1, where: str = "") -> str:
    prefix = f"{where}." if where else ""
    if key not in obj:
        raise FormatError(f"{prefix}{key}: missing field")
    value = obj[key]
    if not isinstance(value, str):
        raise FormatError(f"{prefix}{key}: must be a string")
    if not (min_chars <= len(value) <= max_chars):
        raise FormatError(f"{prefix}{key}: must be {min_chars} to {max_chars} characters")
    return value
