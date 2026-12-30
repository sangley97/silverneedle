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

from collections.abc import Callable, Mapping

import json
import os
import re
from dataclasses import dataclass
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
from core.scanners.install_check import media_exempt, resolves_in_folder, run_paths_in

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
            return _error(args, version, out, NOT_FOUND_SENTENCE, NOT_FOUND_SENTENCE)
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
            folder=target,
        )


def parse_report(
    report: dict[str, Any],
    *,
    exit_code: int | None,
    duration_seconds: float,
    version: str | None,
    command: list[str],
    folder: Path | None = None,
) -> ScanResult:
    """Turn a SkillSpector JSON report into a ScanResult.

    folder is the scanned folder. It is read only to check references the report marks as
    uninspected or missing; without it those references cannot be checked and make the scan
    incomplete. Otherwise this is a pure function.
    """
    findings = [_finding_from_issue(issue) for issue in report.get("issues", [])]
    components = [c.get("path", "") for c in report.get("components", [])]
    coverage = _coverage_from_report(report, components, folder)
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


@dataclass(frozen=True)
class _Item:
    """One gap before it is merged: a file, the reason text, a line (or None), and whether it blocks."""

    item: str
    text: str
    line: int | None
    blocking: bool


def _coverage_from_report(report: dict[str, Any], components: list[str], folder: Path | None = None) -> Coverage:
    """Recompute completeness from the rows, the analyzers, the file counts and the limitations.

    SkillSpector's own is_complete merges several reasons, so it is not used. A scan is complete
    only when nothing below blocks it. Gaps are merged to one line per file and reason.
    """
    completeness = report.get("analysis_completeness")
    if not isinstance(completeness, dict):
        return Coverage(
            scanned=components,
            gaps=[Gap("report", "missing analysis_completeness; coverage unknown")],
            complete=False,
        )
    checker = _ReferenceChecker(folder, components, completeness.get("references") or [])
    raw_rows = completeness.get("ledger_exceptions") or []
    rows = [row for row in raw_rows if isinstance(row, Mapping)]
    items: list[_Item] = []
    if len(rows) != len(raw_rows):
        items.append(_Item("(unknown file)", "ledger row not readable", None, True))

    explained_messages: set[str] = set()
    off: list[str] = []
    for analyzer in completeness.get("analyzer_statuses") or []:
        if not isinstance(analyzer, Mapping):
            continue
        state = str(analyzer.get("status", ""))
        name = str(analyzer.get("analyzer_id", "analyzer"))
        if state in _EXPECTED_OFF_STATES:
            off.append(name)
        elif state == "degraded" and _degraded_explained(analyzer, rows):
            explained_messages.add(_status_message(analyzer))
        elif state in _INCOMPLETE_ANALYZER_STATES:
            items.append(_Item(f"analyzer {name}", f"status {state}", None, True))
    if off:
        # One sentence for all of them: the analyzers are off by configuration, not failures.
        items.append(_Item("các phân tích bằng LLM", f"đang tắt nên không chạy: {', '.join(off)}", None, False))

    for limitation in completeness.get("limitations") or []:
        if str(limitation) not in explained_messages:
            items.append(_Item("scan", str(limitation), None, True))

    for row in rows:
        items.extend(_row_items(row, checker))

    items.extend(_count_items(completeness, rows))

    gaps = _merge(items + checker.items)
    complete = not any(item.blocking for item in items + checker.items)
    # The scanner's own list of components is kept for the report; a folder can hold more.
    return Coverage(scanned=components, gaps=gaps, complete=complete)


def _degraded_explained(analyzer: Mapping[str, Any], rows: list[Mapping[str, Any]]) -> bool:
    """A degraded analyzer is explained when nothing failed, was skipped or is unaccounted, and every
    partial unit has an exception row that names this analyzer. Each row is then judged on its own."""
    if any(analyzer.get(name) != 0 for name in ("failed", "skipped", "unaccounted")):
        return False
    partial = analyzer.get("partial")
    if type(partial) is not int or partial <= 0:
        return False
    analyzer_id = analyzer.get("analyzer_id")
    linked = {
        row.get("path")
        for row in rows
        if isinstance(row.get("analyzers"), list) and analyzer_id in row["analyzers"] and row.get("path")
    }
    return partial == len(linked)


def _status_message(analyzer: Mapping[str, Any]) -> str:
    return str(analyzer.get("message") or f"Analyzer {analyzer.get('analyzer_id')} status: degraded.")


def _count_items(completeness: Mapping[str, Any], rows: list[Mapping[str, Any]]) -> list[_Item]:
    items: list[_Item] = []
    entirely = completeness.get("entirely_uninspected_files", 0)
    partially = completeness.get("partially_inspected_files", 0)
    if type(entirely) is not int or type(partially) is not int:
        return [_Item("scan", "file counts are not numbers; coverage unknown", None, True)]
    if entirely > 0:
        items.append(_Item("scan", f"{entirely} file(s) not inspected at all", None, True))
    named = {row.get("path") for row in rows if row.get("path")}
    if partially > len(named):
        items.append(_Item("scan", f"{partially - len(named)} partly inspected file(s) with no reason given", None, True))
    return items


def _row_items(row: Mapping[str, Any], checker: "_ReferenceChecker") -> list[_Item]:
    reason = row.get("reason_code")
    path = str(row.get("path") or "(unknown file)")
    line = row.get("start_line") if type(row.get("start_line")) is int else None
    if reason == "referenced_uninspected":
        return checker.referenced(path, line, uninspected=True)
    if reason == "reference_missing":
        return checker.missing(path, line)
    message = row.get("message")
    text = f"lý do {reason or 'không rõ'}" + (f": {message}" if message else "")
    return [_Item(path, text, line, True)]


class _ReferenceChecker:
    """Checks references that SkillSpector reports, against the folder that was scanned."""

    def __init__(self, folder: Path | None, components: list[str], references: Any) -> None:
        self.root = folder.resolve() if folder is not None else None
        self.components = set(components)
        self.references = [r for r in references if isinstance(r, Mapping)] if isinstance(references, list) else []
        self.items: list[_Item] = []

    def referenced(self, source: str, line: int | None, uninspected: bool) -> list[_Item]:
        """Every reference on that line is checked: one line can name two files, and the first one may be read."""
        targets: list[str] = []
        for entry in self.references:
            if entry.get("source_path") != source or entry.get("line") != line:
                continue
            # Only a reference SkillSpector did not read is pulled. A resolved one was read and is not a gap.
            if entry.get("status") != "uninspected":
                continue
            target = entry.get("target_path")
            if isinstance(target, str) and target and target not in targets:
                targets.append(target)
        if not targets:
            return [_Item(source, "không rõ file được nhắc tới chưa đọc hết", line, True)]
        items: list[_Item] = []
        for target in targets:
            items.extend(self.target(source, target, line, uninspected))
        return items

    def missing(self, source: str, line: int | None) -> list[_Item]:
        """A reference SkillSpector could not resolve: a command on that line is blocking, anything else is not."""
        if self.root is None:
            return [_Item(source, "tham chiếu không có file; không kiểm tra được", line, True)]
        text_line = _line_of(self.root, source, line)
        paths = run_paths_in(text_line)
        if not paths:
            return [_Item(source, "nhắc tới file không có trong skill; không quét", line, False)]
        return [
            _Item(source, f"chạy {path} nhưng file không có trong skill", line, True)
            for path in paths
            if not resolves_in_folder(self.root, source, path)
        ]

    def target(self, source: str, target: str, line: int | None, uninspected: bool) -> list[_Item]:
        if self.root is None:
            return [_Item(source, f"Chưa đọc hết {target}", line, True)]
        relative = target.replace("\\", "/")
        if _escapes(self.root, source, relative):
            return [_Item(source, f"nhắc tới {target} nằm ngoài skill", line, True)]
        found = _locate(self.root, source, relative)
        if found is None:
            if target in run_paths_in(_line_of(self.root, source, line)):
                return [_Item(source, f"chạy {target} nhưng file không có trong skill", line, True)]
            return [_Item(source, f"nhắc tới {target} nhưng file không có trong skill; không quét", line, False)]
        if found.is_file():
            return [_Item(source, f"Chưa đọc hết {target}", line, True)] if uninspected else []
        if found.is_dir() and self._folder_inspected(found):
            return []
        return [_Item(source, f"Chưa đọc hết {target}", line, True)]

    def _folder_inspected(self, folder: Path) -> bool:
        """Every file under folder is read by SkillSpector or exempt as media, and there is no link."""
        for dirpath, dirnames, filenames in os.walk(folder, followlinks=False):
            for name in dirnames + filenames:
                path = Path(dirpath) / name
                if path.is_symlink():
                    return False
            for name in filenames:
                path = Path(dirpath) / name
                rel = path.relative_to(self.root).as_posix()
                if rel not in self.components and not media_exempt(path):
                    return False
        return True


def _escapes(root: Path, source: str, relative: str) -> bool:
    """True when the reference, read from source's folder, points outside the scanned folder."""
    resolved = (root / Path(source).parent / relative).resolve()
    return not resolved.is_relative_to(root)


def _locate(root: Path, source: str, relative: str) -> Path | None:
    """The first existing file or folder named by relative, searched from source's folder up to root.

    A link on the way is not followed: the reference then counts as not found.
    """
    folder = Path(source).parent
    while True:
        candidate = root / folder / relative
        if _has_link_below(root, candidate):
            return None
        try:
            resolved = candidate.resolve(strict=True)
        except (OSError, ValueError):
            resolved = None
        if resolved is not None and resolved.is_relative_to(root):
            return resolved
        if folder == Path("."):
            return None
        folder = folder.parent


def _has_link_below(root: Path, candidate: Path) -> bool:
    current = candidate
    while current != root and root in current.parents:
        if current.is_symlink():
            return True
        current = current.parent
    return False


def _line_of(root: Path, source: str, line: int | None) -> str:
    if line is None:
        return ""
    try:
        lines = (root / source).read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return ""
    return lines[line - 1] if 0 < line <= len(lines) else ""


def _merge(items: list[_Item]) -> list[Gap]:
    """One Gap per file and reason. Line numbers of the same reason are joined as ranges."""
    order: list[tuple[str, str, bool]] = []
    lines: dict[tuple[str, str, bool], set[int]] = {}
    for item in items:
        key = (item.item, item.text, item.blocking)
        if key not in lines:
            order.append(key)
            lines[key] = set()
        if item.line is not None:
            lines[key].add(item.line)
    gaps: list[Gap] = []
    for key in order:
        name, text, _blocking = key
        numbers = lines[key]
        reason = f"{text} dòng {_ranges(numbers)}" if numbers else text
        gaps.append(Gap(name, reason))
    return gaps


def _ranges(numbers: set[int]) -> str:
    ordered = sorted(numbers)
    parts: list[str] = []
    start = previous = ordered[0]
    for value in ordered[1:] + [None]:
        if value is not None and value == previous + 1:
            previous = value
            continue
        parts.append(str(start) if start == previous else f"{start}-{previous}")
        if value is not None:
            start = previous = value
    return ", ".join(parts)


# Shown to the reader, in Vietnamese, both as the reason for the label and as the "Chưa quét" line.
# Written without a colon so that the reader's line parser keeps the whole sentence. The frontend maps the
# old English gap text (already in stored events) to the same Vietnamese sentence: see reasons.ts.
NOT_FOUND_SENTENCE = (
    "Chưa chạy được SkillSpector vì không tìm thấy chương trình. Cài SkillSpector 2.14.0 "
    "(start-windows.cmd), hoặc đặt SILVERNEEDLE_SKILLSPECTOR_BIN, rồi chạy lại lượt."
)
FAILED_SENTENCE = (
    "SkillSpector chạy lỗi nên chưa quét được skill này. Kiểm tra SkillSpector 2.14.0 rồi chạy lại lượt."
)


def _error(args: list[str], version: str | None, out: Any, message: str, reason: str = FAILED_SENTENCE) -> ScanResult:
    return ScanResult(
        scanner="skillspector",
        status=STATUS_ERROR,
        version=version,
        exit_code=out.returncode,
        duration_seconds=out.duration_seconds,
        command=args,
        coverage=Coverage(gaps=[Gap("skill", reason)]),
        error=message,
    )
