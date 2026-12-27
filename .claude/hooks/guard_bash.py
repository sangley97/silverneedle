"""PreToolUse hook for the Bash and PowerShell tools: block destructive commands in code, before any model choice runs.

Claude Code calls this script before each Bash or PowerShell tool call and sends the call as JSON on
stdin. The script prints one JSON decision on stdout:

  deny  the command is blocked; the reason is shown to the model and to the person
  ask   the command waits for a person to approve it
  (no output) the command goes on to the normal permission rules

The rules are in this file, not in the prompt. Input that cannot be read, has no tool name, or has no
command text is a deny (fail closed). Each decision that is not allow is appended to a log:
runs/guard.log.jsonl under the project, or the path in SILVERNEEDLE_GUARD_LOG. The log keeps the
command text cut to 200 characters and names the tool that made the call.

Run by hand for a test (harmless payloads only):
  echo '{"tool_name":"Bash","tool_input":{"command":"rm -rf x"}}' | python .claude/hooks/guard_bash.py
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
TOOLS = ("Bash", "PowerShell")  # the tools this hook checks; other tools pass through

# "git", optionally with -C <dir> or -c <name=value> before the subcommand.
GIT = r"\bgit\b(?:\s+-[cC]\s+\S+)*\s+"

# Checked against the whole command text (case-insensitive, whitespace collapsed). A match is a deny.
DENY = [
    ("recursive-delete", r"\brm\b[^|;&]*\s(-[a-z]*r[a-z]*|--recursive)\b"),
    ("windows-recursive-delete", r"\b(rd|rmdir|del|erase)\b[^|;&]*\s/s\b"),
    ("powershell-recursive-delete", r"\bremove-item\b[^|;&]*-recurse\b"),
    # PowerShell aliases of Remove-Item (rm, ri, del, rd) with a recursive switch, -r or -Recurse.
    ("powershell-alias-recursive-delete", r"\b(rm|ri|del|erase|rd|rmdir)\b[^|;&]*\s-(r|rec|recu|recur|recurs|recurse)\b"),
    ("disk-format", r"\b(format\s+[a-z]:|diskpart|mkfs(\.\w+)?)\b"),
    ("raw-disk-write", r"\bdd\b[^|;&]*\bof=/dev/"),
    ("shutdown", r"\b(shutdown|reboot|halt)\b(\s|$)"),
    ("git-discard", GIT + r"(reset\s+--hard|clean\b[^|;&]*-[a-z]*f)"),
    ("git-force-push", GIT + r"push\b[^|;&]*(--force|--force-with-lease|\s-f\b)"),
    ("git-force-refspec", GIT + r"push\b[^|;&]*\s\+\S"),  # git push origin +main is a forced update
    ("download-and-run", r"\b(curl|wget|iwr|invoke-webrequest)\b[^\n]*\|\s*(sh|bash|zsh|python3?|iex|pwsh|powershell)\b"),
    ("iex-download", r"\b(iex|invoke-expression)\b[^\n]*\b(irm|invoke-restmethod|iwr|invoke-webrequest)\b"),
    ("permission-widen", r"\bchmod\s+(-r\s+)?777\s+/"),
]

# Checked per command segment (split on ; && || | and newlines). A match is an ask: a person decides.
ASK = [
    ("git-push", r"^" + GIT + r"push\b"),
    ("git-branch-delete", r"^" + GIT + r"branch\s+(-d|--delete)\b"),
    ("delete-file", r"^(sudo\s+)?(rm|ri|del|erase|rd|rmdir|remove-item)\b"),
    ("find-delete", r"^find\b[^|;&]*\s-delete\b"),
    ("package-install", r"^(python3?\s+-m\s+)?(npm|pnpm|yarn|pip|pip3|uv)\s+(install|add|i|ci)\b"),
    ("github-destructive", r"^gh\s+(repo\s+delete|pr\s+merge)\b"),
]

DOWNLOADER = re.compile(r"^(curl|wget|iwr|invoke-webrequest)\b")
RUNNER = re.compile(r"^(sh|bash|zsh|python3?|pwsh|powershell|\./|chmod\s+\+x)")
_SEGMENT_SPLIT = re.compile(r"&&|\|\||;|\||\n")


def decide(command: str) -> tuple[str, str | None, str]:
    """Return (decision, rule, reason). decision is 'deny', 'ask', or 'allow'."""
    text = " ".join(command.split()).lower()
    for rule, pattern in DENY:
        if re.search(pattern, text):
            return "deny", rule, f"blocked by the guard hook ({rule}): this command can destroy data or the machine's state"
    segments = [s.strip() for s in _SEGMENT_SPLIT.split(text) if s.strip()]
    for segment in segments:
        for rule, pattern in ASK:
            if re.search(pattern, segment):
                return "ask", rule, f"a person must approve this command ({rule})"
    # A download on one step and a run on another is a script run that nobody has read.
    if any(DOWNLOADER.search(s) for s in segments) and any(RUNNER.search(s) for s in segments):
        return "ask", "download-then-run", "a person must approve this command (download-then-run)"
    return "allow", None, ""


def _log(decision: str, rule: str | None, command: str, tool: str) -> None:
    path = Path(os.environ.get("SILVERNEEDLE_GUARD_LOG") or LOG_DEFAULT)
    path.parent.mkdir(parents=True, exist_ok=True)
    line = {
        "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "tool": tool,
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
        _log("deny", "unreadable-input", "", "")
        return _output("deny", "guard hook could not read the tool call, so it is blocked")
    name = call.get("tool_name")
    if not isinstance(name, str) or not name:
        _log("deny", "missing-tool-name", "", "")
        return _output("deny", "guard hook found no tool name, so the call is blocked")
    if name not in TOOLS:
        return None
    tool_input = call.get("tool_input")
    command = tool_input.get("command") if isinstance(tool_input, dict) else None
    if not isinstance(command, str):
        _log("deny", "unreadable-command", "", name)
        return _output("deny", "guard hook found no command text, so it is blocked")
    decision, rule, reason = decide(command)
    if decision == "allow":
        return None
    _log(decision, rule, command, name)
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
