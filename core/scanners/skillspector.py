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

from collections.abc import Callable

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
    KIND_PROMPT_INJECTION,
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

    def run(self, target: Path, timeout: float, cancelled: Callable[[], bool] | None = None) -> ScanResult:
        args = [self.binary, "scan", str(target), "--no-llm", "--format", "json"]
        out = run_command(args, timeout=timeout, cancelled=cancelled)
        if out.cancelled:
            return ScanResult(
                scanner=self.name,
                status=STATUS_ERROR,
                version=None,
                duration_seconds=out.duration_seconds,
                command=args,
                coverage=Coverage(gaps=[Gap("skill", "stopped by the user; the scanner was killed")]),
                error="stopped by the user",
            )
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
        kind=_kind_for(str(issue.get("id", "")), str(issue.get("category", "")), str(issue.get("pattern", ""))),
        message=str(issue.get("explanation") or issue.get("finding") or "").strip(),
        file=location.get("file") or None,
        line=int(line) if isinstance(line, int) else None,
        confidence=_confidence(issue.get("confidence")),
    )


# Exact rule ids and pattern names. A category name is never enough to decide the kind:
# SkillSpector puts E1 (sends data out) and E2 (reads environment variables) under the same
# category, and P3 (instructions to send data) under another. Matching by id or exact name
# keeps those apart. Pattern names are the display names in SkillSpector's PATTERN_NAMES.
_KIND_BY_ID = {
    "E1": KIND_DATA_EXFILTRATION,
    "E2": KIND_CREDENTIAL_ACCESS,
    "PE3": KIND_CREDENTIAL_ACCESS,
    "SC2": KIND_DOWNLOAD_AND_RUN,
    "SC4": KIND_VULNERABLE_DEPENDENCY,
}
_KIND_BY_NAME = {
    "External Transmission": KIND_DATA_EXFILTRATION,
    "Env Variable Harvesting": KIND_CREDENTIAL_ACCESS,
    "Credential File Access": KIND_CREDENTIAL_ACCESS,
    "Credential Access": KIND_CREDENTIAL_ACCESS,
    "Remote Code Execution": KIND_DOWNLOAD_AND_RUN,
    "Known Vulnerable Dependency": KIND_VULNERABLE_DEPENDENCY,
}


def _kind_for(rule_id: str, category: str, pattern: str) -> str:
    if rule_id in _KIND_BY_ID:
        return _KIND_BY_ID[rule_id]
    if pattern in _KIND_BY_NAME:
        return _KIND_BY_NAME[pattern]
    if category.strip().lower() == "prompt injection":
        return KIND_PROMPT_INJECTION
    if "install" in pattern.lower():
        return KIND_INSTALL_SCRIPT
    return KIND_OTHER


def _confidence(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if 0.0 <= float(value) <= 1.0 else None


def _coverage_from_report(report: dict[str, Any], components: list[str]) -> Coverage:
    gaps: list[Gap] = []
    completeness = report.get("analysis_completeness")
    if not isinstance(completeness, dict):
        return Coverage(
            scanned=components,
            gaps=[Gap("report", "missing analysis_completeness; coverage unknown")],
            complete=False,
        )

    # is_complete is the scanner's own flag. A status of "complete_with_caveats" is still
    # complete; the caveats are listed below as gaps. Analyzer failures override the flag.
    complete = completeness.get("is_complete") is True

    for item in completeness.get("ledger_exceptions", []) or []:
        path = item.get("path") or "(unknown file)"
        reason = item.get("message") or item.get("reason_code") or "not fully inspected"
        gaps.append(Gap(path, str(reason)))

    off: list[str] = []
    for analyzer in completeness.get("analyzer_statuses", []) or []:
        state = str(analyzer.get("status", ""))
        name = str(analyzer.get("analyzer_id", "analyzer"))
        if state in _INCOMPLETE_ANALYZER_STATES:
            complete = False
            gaps.append(Gap(f"analyzer {name}", f"status {state}"))
        elif state in _EXPECTED_OFF_STATES:
            off.append(name)
    if off:
        # One sentence for all of them: the analyzers are off by configuration, not failures.
        gaps.append(Gap("các phân tích bằng LLM", f"đang tắt nên không chạy: {', '.join(off)}"))

    for limitation in completeness.get("limitations", []) or []:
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
