"""Merge an agent's report into the scanner findings. The agent can only raise severity.

- The agent cannot remove or lower a finding. A lower severity is ignored.
- A report on a file and line that a finding already covers can raise that finding's severity.
- A report on a new place adds an "other" finding. Such a finding can make the label
  REVIEW at most; it cannot block by itself, because blocking needs a finding the scanner
  confirmed.
- A report that names a file outside the target, or a file that does not exist, is dropped.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field, replace

from core.harness.actions import AgentFinding
from core.scanners.base import KIND_OTHER, Finding

_RANK = {"LOW": 1, "MEDIUM": 2, "UNKNOWN": 2, "HIGH": 3, "CRITICAL": 4}


@dataclass
class Escalation:
    findings: list[Finding]
    applied: list[str] = field(default_factory=list)
    dropped: list[str] = field(default_factory=list)


def escalate(
    findings: list[Finding],
    agent_findings: list[AgentFinding],
    file_exists: Callable[[str], bool],
) -> Escalation:
    merged = list(findings)
    result = Escalation(findings=merged)
    for item in agent_findings:
        if not file_exists(item.file):
            result.dropped.append(f"{item.file}: not a file inside the target")
            continue
        index = _covering_index(merged, item)
        if index is None:
            merged.append(Finding(
                scanner="agent",
                rule_id="agent",
                severity=item.severity,
                kind=KIND_OTHER,
                message=item.message,
                file=item.file,
                line=item.line,
            ))
            result.applied.append(f"added concern at {_where(item)} as {item.severity}")
            continue
        current = merged[index]
        if _RANK[item.severity] > _RANK.get(current.severity, _RANK["MEDIUM"]):
            merged[index] = replace(current, severity=item.severity)
            result.applied.append(f"raised {current.rule_id} at {_where(item)} from {current.severity} to {item.severity}")
        else:
            result.applied.append(f"kept {current.rule_id} at {_where(item)} as {current.severity}; agent said {item.severity}")
    return result


def _covering_index(findings: list[Finding], item: AgentFinding) -> int | None:
    if item.line is None:
        return None
    for index, finding in enumerate(findings):
        if finding.file == item.file and finding.line == item.line:
            return index
    return None


def _where(item: AgentFinding) -> str:
    return item.file if item.line is None else f"{item.file}:{item.line}"
