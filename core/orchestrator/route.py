"""Simple routing: code decides how many workers a check gets, from the scanner findings. No model call.

- none:   no finding has a file or line to follow. No worker runs.
- single: exactly one warning location. One worker follows it: the one-agent path.
- split:  two or more warning locations. The dispatcher sends one worker per location, up to
          MAX_WORKERS (core/orchestrator/dispatch.py), strongest first.
- fallback: a scanner did not finish (error or timeout), so the locations may be incomplete.
          The router is not sure where the risk is, so it takes the safe branch: one worker on the
          strongest warning, and every other warning is recorded as not investigated.

Two findings on the same file and line are one location. A finding with no file is its own
location, because there is nothing to merge it with.
"""

from __future__ import annotations

from dataclasses import dataclass

from core.harness.loop import Warning
from core.harness.run import NOT_INVESTIGATED_KINDS
from core.scanners.base import Finding

ROUTE_NONE = "none"
ROUTE_SINGLE = "single"
ROUTE_SPLIT = "split"
ROUTE_FALLBACK = "fallback"
FALLBACK_WORKERS = 1  # the fallback branch never sends more than this many workers

_RANK = {"CRITICAL": 4, "HIGH": 3, "MEDIUM": 2, "UNKNOWN": 2, "LOW": 1}


@dataclass(frozen=True)
class Route:
    kind: str
    # One Warning per location, strongest first. Ties keep the scanner's order, so the first
    # item is the same warning core.harness.run.pick_warning() picks.
    warnings: tuple[Warning, ...]
    locations_total: int
    reason: str = ""  # set for the fallback branch: why the router was not sure


def route(findings: list[Finding], *, scan_complete: bool = True) -> Route:
    # Per location, keep the strongest finding; on a tie, the one that comes first in the list.
    best: dict[tuple, tuple[int, Finding]] = {}
    for index, finding in enumerate(findings):
        if finding.kind in NOT_INVESTIGATED_KINDS:
            continue
        if finding.file is None:
            key: tuple = ("unlocated", index)
        else:
            key = ("located", finding.file, finding.line)
        current = best.get(key)
        if current is None or _rank(finding) > _rank(current[1]):
            best[key] = (index, finding)
    # Strongest first; on a tie, the earlier finding first. This is the order pick_warning() uses.
    ordered = sorted(best.values(), key=lambda item: (-_rank(item[1]), item[0]))
    warnings = tuple(_warning(finding) for _, finding in ordered)
    if not warnings:
        kind = ROUTE_NONE
    elif not scan_complete:
        kind = ROUTE_FALLBACK
    elif len(warnings) == 1:
        kind = ROUTE_SINGLE
    else:
        kind = ROUTE_SPLIT
    reason = "máy quét chưa xong, chưa chắc đủ vị trí: chỉ một worker" if kind == ROUTE_FALLBACK else ""
    return Route(kind=kind, warnings=warnings, locations_total=len(warnings), reason=reason)


def _rank(finding: Finding) -> int:
    return _RANK.get(finding.severity, _RANK["MEDIUM"])


def _warning(finding: Finding) -> Warning:
    return Warning(file=finding.file, line=finding.line, severity=finding.severity,
                   kind=finding.kind, message=finding.message)
