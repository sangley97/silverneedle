"""PreToolUse hook for the Bash tool: block destructive commands in code, before any model choice runs.

Claude Code calls this script before each Bash tool call and sends the call as JSON on stdin.
The script prints one JSON decision on stdout:

  deny  the command is blocked; the reason is shown to the model and to the person
  ask   the command waits for a person to approve it
  (no output) the command goes on to the normal permission rules

The rules are in this file, not in the prompt. A failure to read the input is a deny (fail
closed). Each decision is appended to a log: runs/guard.log.jsonl under the project, or the
path in SILVERNEEDLE_GUARD_LOG. The log keeps the command text cut to 200 characters.

Run by hand for a test:  echo '{"tool_name":"Bash","tool_input":{"command":"rm -rf x"}}' | python .claude/hooks/guard_bash.py
"""

from __future__ import annotations

import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[2]
LOG_DEFAULT = PROJECT / "runs" / "guard.log.jsonl"
MAX_LOGGED = 200

# Checked against the whole command text (case-insensitive). A match is a deny.
DENY = [
    ("recursive-delete", r"\brm\b[^|;&]*\s(-[a-z]*r[a-z]*|--recursive)\b"),
    ("windows-recursive-delete", r"\b(rd|rmdir|del|erase)\b[^|;&]*\s/s\b"),
    ("powershell-recursive-delete", r"\bremove-item\b[^|;&]*-recurse\b"),
    ("disk-format", r"\b(format\s+[a-z]:|diskpart|mkfs(\.\w+)?)\b"),
    ("raw-disk-write", r"\bdd\b[^|;&]*\bof=/dev/"),
    ("shutdown", r"\b(shutdown|reboot|halt)\b(\s|$)"),
    ("git-discard", r"\bgit\s+(reset\s+--hard|clean\b[^|;&]*-[a-z]*f)"),
    ("git-force-push", r"\bgit\s+push\b[^|;&]*(--force|--force-with-lease|\s-f\b)"),
    ("download-and-run", r"\b(curl|wget|iwr|invoke-webrequest)\b[^\n]*\|\s*(sh|bash|zsh|python3?|iex|pwsh|powershell)\b"),
    ("iex-download", r"\b(iex|invoke-expression)\b[^\n]*\b(irm|invoke-restmethod|iwr|invoke-webrequest)\b"),
    ("permission-widen", r"\bchmod\s+(-r\s+)?777\s+/"),
]

# Checked per command segment (split on ; && || | and newlines). A match is an ask.
ASK = [
    ("git-push", r"^git\s+push\b"),
    ("delete-file", r"^(sudo\s+)?rm\b"),
    ("package-install", r"^(npm|pnpm|yarn|pip|pip3|uv)\s+(install|add)\b"),
]

_SEGMENT_SPLIT = re.compile(r"&&|\|\||;|\||\n")


def decide(command: str) -> tuple[str, str | None, str]:
    """Return (decision, rule, reason). decision is 'deny', 'ask', or 'allow'."""
    text = " ".join(command.split()).lower()
    for rule, pattern in DENY:
        if re.search(pattern, text):
            return "deny", rule, f"blocked by the guard hook ({rule}): this command can destroy data or the machine's state"
    for segment in _SEGMENT_SPLIT.split(text):
        segment = segment.strip()
        for rule, pattern in ASK:
            if re.search(pattern, segment):
                return "ask", rule, f"a person must approve this command ({rule})"
    return "allow", None, ""


def _log(decision: str, rule: str | None, command: str) -> None:
    path = Path(os.environ.get("SILVERNEEDLE_GUARD_LOG") or LOG_DEFAULT)
    path.parent.mkdir(parents=True, exist_ok=True)
    line = {
        "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "tool": "Bash",
        "decision": decision,
        "rule": rule,
        "command": command[:MAX_LOGGED],
    }
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(line, ensure_ascii=False) + "\n")


def main(stdin_text: str) -> str | None:
    """Return the JSON text to print, or None for no output."""
    try:
        call = json.loads(stdin_text)
        if not isinstance(call, dict):
            raise ValueError("input is not an object")
    except ValueError:
        _log("deny", "unreadable-input", "")
        return _output("deny", "guard hook could not read the tool call, so it is blocked")
    if call.get("tool_name") != "Bash":
        return None
    tool_input = call.get("tool_input")
    command = tool_input.get("command") if isinstance(tool_input, dict) else None
    if not isinstance(command, str):
        _log("deny", "unreadable-command", "")
        return _output("deny", "guard hook found no command text, so it is blocked")
    decision, rule, reason = decide(command)
    if decision == "allow":
        return None
    _log(decision, rule, command)
    return _output(decision, reason)


def _output(decision: str, reason: str) -> str:
    return json.dumps({
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": decision,
            "permissionDecisionReason": reason,
        }
    }, ensure_ascii=False)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    out = main(sys.stdin.read())
    if out is not None:
        print(out)
    sys.exit(0)
