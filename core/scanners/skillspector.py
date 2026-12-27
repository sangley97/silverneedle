"""Adapter for the SkillSpector scanner (static mode, no LLM).

Exit codes, as observed with SkillSpector 2.14.0:
  0  scan finished, no risk reported
  1  scan finished, risk reported (this is a result, not a scanner failure)
  other  scanner failure

--output is refused on Windows, so the JSON report is read from stdout.
Only stdout is parsed; stderr is kept for error messages.
The tool's own recommendation field is not carried into ScanResult, so its
"safe" wording never reaches the user. Labels come from core/verdict.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

from core.scanners.base import (
    KIND_CREDENTIAL_ACCESS,
    KIND_DATA_EXFILTRATION,
    KIND_DOWNLOAD_AND_RUN,
    KIND_INSTALL_SCRIPT,
    KIND_OTHER,
    KIND_VULNERABLE_DEPENDENCY,
    SEVERITIES,
    STATUS_ERROR,
    STATUS_OK,
    STATUS_TIMEOUT,
    Coverage,
    Finding,
    Gap,
    ScanResult,
    Scanner,
    run_command,
)

BIN_ENV = "SILVERNEEDLE_SKILLSPECTOR_BIN"
DEFAULT_BIN = "skillspector"
EXIT_CLEAN = 0
EXIT_RISK = 1
# Analyzer statuses that mean the analyzer did not finish its work.
_INCOMPLETE_ANALYZER_STATES = {"failed", "degraded", "partial", "skipped"}
# Analyzer statuses that are expected under --no-llm and are reported as gaps without
# making the scan incomplete.
_EXPECTED_OFF_STATES = {"disabled"}


class SkillSpectorScanner(Scanner):
    name = "skillspector"

    def __init__(self, binary: str | None = None) -> None:
        self.binary = binary or os.environ.get(BIN_ENV) or DEFAULT_BIN

    def version(self) -> str | None:
        out = run_command([self.binary, "--version"], timeout=60)
        match = re.search(r"(\d+\.\d+\.\d+)", out.stdout)
        return match.group(1) if match else None

    def run(self, target: Path, timeout: float) -> ScanResult:
        args = [self.binary, "scan", str(target), "--no-llm", "--format", "json"]
        out = run_command(args, timeout=timeout)
        version = self.version()
        if out.timed_out:
            return ScanResult(
                scanner=self.name,
                status=STATUS_TIMEOUT,
                version=version,
                duration_seconds=out.duration_seconds,
                command=args,
                coverage=Coverage(gaps=[Gap("skill", f"timed out after {timeout:g} s")]),
                error=f"timed out after {timeout:g} s",
            )
        if out.not_found:
            return _error(args, version, out, out.stderr)
        if out.returncode not in (EXIT_CLEAN, EXIT_RISK):
            return _error(args, version, out, f"exit {out.returncode}: {out.stderr.strip()[:500]}")
        try:
            report = json.loads(out.stdout)
        except ValueError:
            return _error(args, version, out, "stdout is not a JSON report")
        return parse_report(
            report,
            exit_code=out.returncode,
            duration_seconds=out.duration_seconds,
            version=version,
            command=args,
        )


def parse_report(
    report: dict[str, Any],
    *,
    exit_code: int | None,
    duration_seconds: float,
    version: str | None,
    command: list[str],
) -> ScanResult:
    """Turn a SkillSpector JSON report into a ScanResult. Pure function, no I/O."""
    findings = [_finding_from_issue(issue) for issue in report.get("issues", [])]
    components = [c.get("path", "") for c in report.get("components", [])]
    coverage = _coverage_from_report(report, components)
    execution_ok = report.get("execution_successful", True) is not False
    status = STATUS_OK if execution_ok else STATUS_ERROR
    error = None if execution_ok else "report says execution was not successful"
    return ScanResult(
        scanner="skillspector",
        status=status,
        version=version,
        exit_code=exit_code,
        duration_seconds=duration_seconds,
        command=command,
        findings=findings,
        coverage=coverage,
        error=error,
    )


def _finding_from_issue(issue: dict[str, Any]) -> Finding:
    severity = str(issue.get("severity", "UNKNOWN")).upper()
    if severity not in SEVERITIES:
        severity = "UNKNOWN"
    location = issue.get("location") or {}
    line = location.get("start_line")
    return Finding(
        scanner="skillspector",
        rule_id=str(issue.get("id", "")),
        severity=severity,
        kind=_kind_for(str(issue.get("category", "")), str(issue.get("pattern", ""))),
        message=str(issue.get("explanation") or issue.get("finding") or "").strip(),
        file=location.get("file") or None,
        line=int(line) if isinstance(line, int) else None,
    )


def _kind_for(category: str, pattern: str) -> str:
    text = f"{category} {pattern}".lower()
    if "exfiltration" in text or "external transmission" in text:
        return KIND_DATA_EXFILTRATION
    if "credential" in text:
        return KIND_CREDENTIAL_ACCESS
    if "download" in text and ("execut" in text or "run" in text):
        return KIND_DOWNLOAD_AND_RUN
    if "vulnerab" in text:
        return KIND_VULNERABLE_DEPENDENCY
    if "install" in text:
        return KIND_INSTALL_SCRIPT
    return KIND_OTHER


def _coverage_from_report(report: dict[str, Any], components: list[str]) -> Coverage:
    gaps: list[Gap] = []
    completeness = report.get("analysis_completeness")
    if not isinstance(completeness, dict):
        return Coverage(
            scanned=components,
            gaps=[Gap("report", "missing analysis_completeness; coverage unknown")],
            complete=False,
        )

    complete = completeness.get("is_complete") is True and completeness.get("status") == "complete"

    for item in completeness.get("ledger_exceptions", []) or []:
        path = item.get("path") or "(unknown file)"
        reason = item.get("message") or item.get("reason_code") or "not fully inspected"
        gaps.append(Gap(path, str(reason)))

    for analyzer in completeness.get("analyzer_statuses", []) or []:
        state = str(analyzer.get("status", ""))
        name = str(analyzer.get("analyzer_id", "analyzer"))
        if state in _INCOMPLETE_ANALYZER_STATES:
            complete = False
            gaps.append(Gap(f"analyzer {name}", f"status {state}"))
        elif state in _EXPECTED_OFF_STATES:
            gaps.append(Gap(f"analyzer {name}", "not run (LLM analysis off)"))

    for limitation in completeness.get("limitations", []) or []:
        complete = False
        gaps.append(Gap("scan", str(limitation)))

    return Coverage(scanned=components, gaps=gaps, complete=complete)


def _error(args: list[str], version: str | None, out: Any, message: str) -> ScanResult:
    return ScanResult(
        scanner="skillspector",
        status=STATUS_ERROR,
        version=version,
        exit_code=out.returncode,
        duration_seconds=out.duration_seconds,
        command=args,
        coverage=Coverage(gaps=[Gap("skill", "scanner failed; nothing reliable scanned")]),
        error=message,
    )
