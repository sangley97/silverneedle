"""Schema check for the one JSON action the model returns per turn.

The model's reply is parsed strictly: it must be one JSON object, with a known action
name, no extra keys, and typed fields within size limits. Anything else is a format
error, and the loop decides what to do with it. Nothing here runs a tool.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

from core.scanners.base import SEVERITIES

ACTION_LIST = "list_files"
ACTION_READ = "read_file"
ACTION_GREP = "grep"
ACTION_REPORT = "report"
TOOL_ACTIONS = (ACTION_LIST, ACTION_READ, ACTION_GREP)

MAX_PATH_CHARS = 300
MAX_SEARCH_CHARS = 200
MAX_REPORT_FINDINGS = 20
MAX_MESSAGE_CHARS = 300
MAX_QUOTE_CHARS = 200
MAX_SUMMARY_CHARS = 800
MAX_START_LINE = 1_000_000
MAX_NOTE_CHARS = 200  # the agent's one-line conclusion about a tool result


class FormatError(ValueError):
    """The model reply does not match the action schema."""


@dataclass(frozen=True)
class AgentFinding:
    file: str
    line: int
    quote: str  # exact text copied from that line; the gate checks it against the file
    severity: str
    message: str


@dataclass(frozen=True)
class Action:
    name: str
    args: dict[str, Any] = field(default_factory=dict)
    findings: tuple[AgentFinding, ...] = ()
    summary: str = ""
    note: str = ""  # optional; kept out of key() so a note never changes repeat detection

    def key(self) -> str:
        """Identity used to detect the same call repeated."""
        return json.dumps({"name": self.name, "args": self.args}, sort_keys=True)


def parse_action(raw: str) -> Action:
    text = raw.strip()
    try:
        obj = json.loads(text)
    except ValueError as exc:
        raise FormatError("reply is not valid JSON") from exc
    if not isinstance(obj, dict):
        raise FormatError("reply must be one JSON object")
    name = obj.get("action")
    if name == ACTION_LIST:
        _only_keys(obj, {"action", "path", "note"})
        return Action(ACTION_LIST, {"path": _text(obj, "path", default=".", max_chars=MAX_PATH_CHARS)},
                      note=_note(obj))
    if name == ACTION_READ:
        _only_keys(obj, {"action", "path", "start_line", "note"})
        return Action(ACTION_READ, {
            "path": _text(obj, "path", max_chars=MAX_PATH_CHARS),
            "start_line": _line_number(obj, "start_line", default=1),
        }, note=_note(obj))
    if name == ACTION_GREP:
        _only_keys(obj, {"action", "text", "path", "note"})
        search = _text(obj, "text", min_chars=2, max_chars=MAX_SEARCH_CHARS)
        return Action(ACTION_GREP, {"text": search, "path": _text(obj, "path", default=".", max_chars=MAX_PATH_CHARS)},
                      note=_note(obj))
    if name == ACTION_REPORT:
        _only_keys(obj, {"action", "findings", "summary"})
        findings = _findings(obj.get("findings"))
        summary = _text(obj, "summary", default="", max_chars=MAX_SUMMARY_CHARS)
        return Action(ACTION_REPORT, findings=findings, summary=summary)
    raise FormatError("unknown or missing action")


def _note(obj: dict[str, Any]) -> str:
    return _text(obj, "note", default="", max_chars=MAX_NOTE_CHARS)


def _only_keys(obj: dict[str, Any], allowed: set[str]) -> None:
    extra = set(obj) - allowed
    if extra:
        raise FormatError(f"unexpected keys: {sorted(extra)}")


def _line_number(obj: dict[str, Any], key: str, *, default: int) -> int:
    if key not in obj:
        return default
    value = obj[key]
    if not isinstance(value, int) or isinstance(value, bool) or not (1 <= value <= MAX_START_LINE):
        raise FormatError(f"{key} must be a whole number from 1 to {MAX_START_LINE}")
    return value


def _text(obj: dict[str, Any], key: str, *, default: str | None = None, min_chars: int = 1, max_chars: int) -> str:
    if key not in obj:
        if default is None:
            raise FormatError(f"missing field: {key}")
        return default
    value = obj[key]
    if not isinstance(value, str):
        raise FormatError(f"{key} must be a string")
    if not (min_chars <= len(value) <= max_chars):
        raise FormatError(f"{key} must be {min_chars} to {max_chars} characters")
    return value


def _findings(value: Any) -> tuple[AgentFinding, ...]:
    if not isinstance(value, list):
        raise FormatError("findings must be a list")
    if len(value) > MAX_REPORT_FINDINGS:
        raise FormatError(f"at most {MAX_REPORT_FINDINGS} findings")
    out: list[AgentFinding] = []
    for item in value:
        if not isinstance(item, dict):
            raise FormatError("each finding must be an object")
        _only_keys(item, {"file", "line", "quote", "severity", "message"})
        line = item.get("line")
        if not isinstance(line, int) or isinstance(line, bool) or line < 1:
            raise FormatError("line must be a positive integer")
        severity = item.get("severity")
        if severity not in SEVERITIES:
            raise FormatError(f"severity must be one of {', '.join(SEVERITIES)}")
        quote = _text(item, "quote", min_chars=1, max_chars=MAX_QUOTE_CHARS)
        out.append(
            AgentFinding(
                file=_text(item, "file", max_chars=MAX_PATH_CHARS),
                line=line,
                quote=quote,
                severity=severity,
                message=_text(item, "message", max_chars=MAX_MESSAGE_CHARS),
            )
        )
    return tuple(out)
