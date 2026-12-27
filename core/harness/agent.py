"""Load the investigator agent definition: the only source of its system prompt.

The definition is .claude/agents/investigator.md at the repository root. It has a YAML-style
frontmatter block between two "---" lines and a body. The body is the system prompt, sent to
the model unchanged (only surrounding whitespace is removed). The frontmatter holds:

  name         required, non-empty
  description  required, non-empty
  tools        required, comma-separated; each name must be in TOOL_MAP
  model        required; must equal the pinned model in claude_cli.DEFAULT_MODEL

TOOL_MAP turns the Claude Code names into the harness's own read-only tools. Any other name
is refused, so a definition cannot grant a tool the harness does not have. Nothing here
starts a process or reads a file other than the definition.

The SHA-256 of the whole file (bytes as stored) is recorded in each trace, so a run can be
matched to the exact prompt that produced it.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from core.harness.claude_cli import DEFAULT_MODEL

REPO_ROOT = Path(__file__).resolve().parents[2]
AGENT_DIR = REPO_ROOT / ".claude" / "agents"
AGENT_RELATIVE = ".claude/agents/investigator.md"
AGENT_FILE = AGENT_DIR / "investigator.md"

# Claude Code tool name -> harness tool name (core/harness/tools.py TOOL_SPECS).
TOOL_MAP: dict[str, str] = {"Read": "read_file", "Grep": "grep", "Glob": "list_files"}
_REQUIRED_KEYS = ("name", "description", "tools", "model")


class AgentPromptError(Exception):
    """The agent definition is missing or does not follow the rules above. The message says why."""


@dataclass(frozen=True)
class AgentPrompt:
    name: str
    description: str
    tools: tuple[str, ...]  # harness tool names, in the order written in the file
    model: str
    text: str  # the system prompt sent to the model
    sha256: str  # hex digest of the file bytes
    file: str = AGENT_RELATIVE  # path shown in messages and traces, relative to the repository root

    def provenance(self) -> dict[str, Any]:
        return {
            "file": self.file,
            "name": self.name,
            "model": self.model,
            "tools": list(self.tools),
            "sha256": self.sha256,
        }


def load_agent_prompt(path: Path = AGENT_FILE) -> AgentPrompt:
    rel = f".claude/agents/{Path(path).name}"
    try:
        raw = Path(path).read_bytes()
    except FileNotFoundError:
        raise AgentPromptError(f"agent definition not found: {rel}") from None
    except OSError as exc:
        raise AgentPromptError(f"cannot read agent definition {rel}: {exc.strerror}") from None

    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise AgentPromptError(f"{rel} is not UTF-8 text") from None
    text = text.replace("\r\n", "\n")

    lines = text.split("\n")
    if not lines or lines[0] != "---":
        raise AgentPromptError(f"{rel}: frontmatter must start with a '---' line")
    try:
        close = lines.index("---", 1)
    except ValueError:
        raise AgentPromptError(f"{rel}: frontmatter is not closed by a '---' line") from None

    fields = _parse_frontmatter(lines[1:close], rel)
    body = "\n".join(lines[close + 1 :]).strip()
    if not body:
        raise AgentPromptError(f"{rel}: the body after the frontmatter is empty; it is the system prompt")

    tools = _parse_tools(fields["tools"], rel)
    model = fields["model"]
    if model != DEFAULT_MODEL:
        raise AgentPromptError(
            f"{rel}: model '{model}' is not the pinned model '{DEFAULT_MODEL}'"
        )
    return AgentPrompt(
        name=fields["name"],
        description=fields["description"],
        tools=tools,
        model=model,
        text=body,
        sha256=hashlib.sha256(raw).hexdigest(),
        file=rel,
    )


def _parse_frontmatter(lines: list[str], rel: str) -> dict[str, str]:
    fields: dict[str, str] = {}
    for number, line in enumerate(lines, 2):
        if not line.strip():
            continue
        key, sep, value = line.partition(":")
        key = key.strip()
        if not sep or not key or line[0] in " \t":
            raise AgentPromptError(f"{rel}: frontmatter line {number} must be 'key: value'")
        if key not in _REQUIRED_KEYS:
            raise AgentPromptError(f"{rel}: unknown frontmatter key '{key}'")
        if key in fields:
            raise AgentPromptError(f"{rel}: frontmatter key '{key}' appears twice")
        fields[key] = value.strip()
    for key in _REQUIRED_KEYS:
        if not fields.get(key):
            raise AgentPromptError(f"{rel}: frontmatter key '{key}' is missing or empty")
    return fields


def _parse_tools(value: str, rel: str) -> tuple[str, ...]:
    names = [part.strip() for part in value.split(",")]
    if any(not name for name in names):
        raise AgentPromptError(f"{rel}: 'tools' has an empty entry")
    mapped: list[str] = []
    for name in names:
        if name not in TOOL_MAP:
            allowed = ", ".join(TOOL_MAP)
            raise AgentPromptError(f"{rel}: tool '{name}' is not allowed; allowed tools: {allowed}")
        if TOOL_MAP[name] in mapped:
            raise AgentPromptError(f"{rel}: tool '{name}' is listed twice")
        mapped.append(TOOL_MAP[name])
    return tuple(mapped)
