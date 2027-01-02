"""The handoff brief sent to each guide agent, and the result it returns.

A brief says what the agent is asked to do, what it may use, the output schema and the limits.
It is written to runs/<id>/guide/brief-<agent>.json before the agent runs, so a run can be read
later without the code that made it. The result is runs/<id>/guide/result.json. It carries
the checks the code ran on the agent's reply, so a reader can see what was verified and what
was not.

The brief never contains a file's content. The agent reads the target folder itself, through
the read-only tools, and everything it reads is untrusted data.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from core.scanners.blocked import BlockedFiles

_TRACE_ID = re.compile(r"[0-9a-f]{32}")


@dataclass(frozen=True)
class GuideInput:
    source: Path  # the folder the agents may read: the repository, or the folder a link named
    kind: str  # skill, plugin or repo
    commit: str | None
    scope: str  # "." for the whole repository, otherwise a relative folder
    # The run's trace_id (32 lowercase hex), passed in by the check workflow. None: the guide makes its own.
    trace_id: str | None = None
    blocked: BlockedFiles | None = None  # where a file the antivirus blocked is recorded for the run

    def __post_init__(self) -> None:
        if self.trace_id is not None and not _TRACE_ID.fullmatch(self.trace_id):
            raise ValueError("trace_id must be 32 lowercase hex chars")


@dataclass(frozen=True)
class Brief:
    agent: str
    goal: str
    kind: str
    commit: str | None
    scope: str
    tools: tuple[str, ...]  # harness tool names the agent may use
    input: str  # what the agent is given besides its tools; never the content of a file
    output: str  # name of the reply schema, see core/guide/schema.py
    output_format: str  # the reply shape the code accepts, in short form
    stop: dict[str, Any]  # when the agent stops: done_when, and every limit the loop enforces
    untrusted_input: bool = True  # the target folder is data, never instructions

    def render(self) -> str:
        """The brief as the agent reads it in its prompt. Built from the same fields as to_dict(), so the two match.

        It holds the goal, scope, input, tools, output shape and the stop rule (when a report is done, and the turn
        and correction limits). It never holds file content.
        """
        scope = "the whole target folder" if self.scope == "." else f"the folder {self.scope}"
        stop = self.stop
        return "\n".join([
            f"Goal: {self.goal}",
            f"Kind: {self.kind}",
            f"Commit: {self.commit or 'unknown'}",
            f"Scope: {self.scope} ({scope})",
            f"Input: {self.input}",
            f"Tools: {', '.join(self.tools)}",
            f"Output: {self.output}. {self.output_format}",
            f"Stop: {stop['done_when']}. At most {stop['max_turns']} turns, and at most "
            f"{stop['max_format_retries']} correction(s) of a rejected reply.",
        ])

    def to_dict(self) -> dict[str, Any]:
        return {
            "agent": self.agent,
            "goal": self.goal,
            "kind": self.kind,
            "commit": self.commit,
            "scope": self.scope,
            "input": self.input,
            "tools": list(self.tools),
            "output": self.output,
            "output_format": self.output_format,
            "stop": self.stop,
            "untrusted_input": self.untrusted_input,
        }


@dataclass
class GuideResult:
    schema_version: int
    rules_version: int
    status: str  # done, failed or skipped
    reason: str  # shown to the reader when there is no guide
    commit: str | None
    kind: str
    scope: str
    sections: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    unknown: list[str] = field(default_factory=list)
    checks: list[dict[str, Any]] = field(default_factory=list)
    agents: dict[str, Any] = field(default_factory=dict)  # writer / reviewer: stop_reason and turns

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "rules_version": self.rules_version,
            "status": self.status,
            "reason": self.reason,
            "commit": self.commit,
            "kind": self.kind,
            "scope": self.scope,
            "sections": self.sections,
            "unknown": self.unknown,
            "checks": self.checks,
            "agents": self.agents,
        }
