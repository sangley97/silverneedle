"""Adapter for Gitleaks 8.30.1: keys and tokens written in the files of the repository.

The repository must not be able to hide a key from this scan:

  .gitleaksignore      Gitleaks reads the one in the folder it scans, whatever --gitleaks-ignore-path says.
                       So a copy of the folder is scanned, and in the copy the file has another name.
  .gitleaks.toml       replaced by our own --config, which keeps the default rules.
  gitleaks:allow       --ignore-gitleaks-allow.

The default rules also skip some files by name (lock files, images, node_modules and the like).

The value of a key is never kept: the report is redacted, only the rule id, file and lines are read from
it, and nothing the program prints goes into a result. Nothing in the target is run.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
import time
from collections.abc import Callable
from pathlib import Path

from core.scanners.base import (
    KIND_EXPOSED_SECRET,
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

BIN_ENV = "SILVERNEEDLE_GITLEAKS_BIN"
DEFAULT_BIN = "gitleaks"
IGNORE_FILE = ".gitleaksignore"
SCANNED_SUFFIX = ".sn-scanned"  # the name an ignore file has in the copy
CONFIG = "[extend]\nuseDefault = true\n"
HIDDEN_LINE = "[dòng này được ẩn vì có thể chứa khoá bí mật]"
_RULE_ID = re.compile(r"[\w.-]{1,100}")
_LOG_ERROR = re.compile(r"(?m)^\S+ (?:ERR|FTL) ")

# Shown to the reader. Written without a colon so that the reader's line parser keeps the whole sentence.
# The same two sentences are in apps/web/src/domain/reasons.ts.
NOT_FOUND_SENTENCE = (
    "Chưa chạy được Gitleaks vì không tìm thấy chương trình. Chạy lại start-windows.cmd để tải Gitleaks 8.30.1, hoặc đặt SILVERNEEDLE_GITLEAKS_BIN, rồi chạy lại lượt."
)
FAILED_SENTENCE = (
    "Gitleaks chạy lỗi nên chưa tìm được khoá bí mật trong repo này. Kiểm tra Gitleaks 8.30.1 rồi chạy lại lượt."
)


class _Stop(Exception):
    """Out of time, or the user stopped the run, while the folder was being copied."""


class GitleaksScanner(Scanner):
    name = "gitleaks"

    def __init__(self, binary: str | None = None) -> None:
        self.binary = binary or os.environ.get(BIN_ENV) or DEFAULT_BIN

    def version(self) -> str | None:
        out = run_command([self.binary, "version"], timeout=60)
        match = re.search(r"(\d+\.\d+\.\d+)", out.stdout)
        return match.group(1) if match else None

    def run(self, target: Path, timeout: float, cancelled: Callable[[], bool] | None = None) -> ScanResult:
        started = time.monotonic()
        deadline = started + timeout

        def spent() -> float:
            return time.monotonic() - started

        probe = run_command([self.binary, "version"], timeout=min(timeout, 60), cancelled=cancelled)
        if probe.not_found:
            return _failed([self.binary, "version"], None, spent(), NOT_FOUND_SENTENCE)
        match = re.search(r"(\d+\.\d+\.\d+)", probe.stdout)
        version = match.group(1) if match else None
        args: list[str] = []
        try:
            with tempfile.TemporaryDirectory(prefix="sn-gl-", ignore_cleanup_errors=True) as work_dir:
                work = Path(work_dir)
                copy, ignore, config, report = work / "copy", work / "ignore", work / "config.toml", work / "report.json"
                copy.mkdir()
                ignore.mkdir()
                config.write_text(CONFIG, encoding="utf-8")
                scanned, names, gaps = _copy(Path(target), copy, deadline, cancelled)
                args = [
                    self.binary, "dir", str(copy),
                    "--config", str(config),
                    "--gitleaks-ignore-path", str(ignore),
                    "--ignore-gitleaks-allow",
                    "--redact=100",
                    "--exit-code", "0",
                    "--no-banner",
                    "--no-color",
                    "-f", "json",
                    "-r", str(report),
                ]
                out = run_command(args, timeout=max(deadline - time.monotonic(), 0.1), cwd=work, cancelled=cancelled)
                if out.cancelled:
                    return _failed(args, version, spent(), "stopped by the user")
                if out.timed_out:
                    return _failed(args, version, spent(), FAILED_SENTENCE, status=STATUS_TIMEOUT)
                if out.returncode != 0:
                    return _failed(args, version, spent(), FAILED_SENTENCE, exit_code=out.returncode)
                findings = _findings(report, copy, names)
        except _Stop:
            return _failed(args, version, spent(), FAILED_SENTENCE, status=STATUS_TIMEOUT)
        except (OSError, ValueError, RecursionError):
            # The message of the exception can quote the report, so it is not kept.
            return _failed(args, version, spent(), FAILED_SENTENCE)
        if _LOG_ERROR.search(out.stderr):
            gaps.append(Gap("skill", "Gitleaks báo lỗi khi đọc, nên có thể còn file chưa được tìm khoá"))
        return ScanResult(
            scanner=self.name,
            status=STATUS_OK,
            version=version,
            exit_code=out.returncode,
            duration_seconds=spent(),
            command=args,
            findings=findings,
            coverage=Coverage(scanned=scanned, gaps=gaps, complete=not gaps),
        )


def _copy(
    target: Path, copy: Path, deadline: float, cancelled: Callable[[], bool] | None
) -> tuple[list[str], dict[str, str], list[Gap]]:
    """Copy the regular files of target, without links and .git. Returns the files copied, the names changed
    in the copy (copy name -> real name) and a gap for each file that could not be copied."""
    scanned: list[str] = []
    names: dict[str, str] = {}
    gaps: list[Gap] = []
    for dirpath, dirnames, filenames in os.walk(target):
        folder = Path(dirpath)
        dirnames[:] = sorted(d for d in dirnames if d != ".git" and not (folder / d).is_symlink())
        for name in sorted(filenames):
            if time.monotonic() >= deadline or (cancelled is not None and cancelled()):
                raise _Stop()
            source = folder / name
            if source.is_symlink() or not source.is_file():
                continue
            rel = source.relative_to(target).as_posix()
            copied = rel + SCANNED_SUFFIX if name.lower() == IGNORE_FILE else rel
            destination = copy / copied
            try:
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(source, destination)
            except OSError:
                gaps.append(Gap(rel, "không chép được file này để tìm khoá bí mật"))
                continue
            scanned.append(rel)
            if copied != rel:
                names[copied] = rel
    return scanned, names, gaps


def _findings(report: Path, copy: Path, names: dict[str, str]) -> list[Finding]:
    """Read the rule id, file and lines of each row. Anything unexpected raises ValueError."""
    rows = json.loads(report.read_text(encoding="utf-8"))
    if not isinstance(rows, list):
        raise ValueError("report is not a list")
    findings: list[Finding] = []
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("row is not an object")
        rule, file, line, end = row.get("RuleID"), row.get("File"), row.get("StartLine"), row.get("EndLine")
        if not isinstance(file, str) or type(line) is not int or line < 1:
            raise ValueError("row has no file or line")
        rel = Path(os.path.relpath(file, copy)).as_posix()
        if rel.startswith(".."):
            raise ValueError("row names a file outside the copy")
        rule = rule if isinstance(rule, str) and _RULE_ID.fullmatch(rule) else "unknown-rule"
        findings.append(
            Finding(
                scanner="gitleaks",
                rule_id=rule,
                severity="MEDIUM",
                kind=KIND_EXPOSED_SECRET,
                message=f"possible secret in the file ({rule})",
                file=names.get(rel, rel),
                line=line,
                end_line=end if type(end) is int and end >= line else line,
            )
        )
    return findings


def _failed(
    args: list[str], version: str | None, seconds: float, sentence: str,
    status: str = STATUS_ERROR, exit_code: int | None = None,
) -> ScanResult:
    return ScanResult(
        scanner="gitleaks",
        status=status,
        version=version,
        exit_code=exit_code,
        duration_seconds=seconds,
        command=args,
        coverage=Coverage(gaps=[Gap("skill", sentence)]),
        error=sentence,
    )


def mask_secrets(root: Path, findings: list[Finding]) -> None:
    """Replace the lines that hold a key with a fixed text, so nothing that reads the folder afterwards can
    repeat the value. Line numbers stay the same. Only for a folder the app downloaded itself."""
    root = Path(root).resolve()
    spans: dict[str, list[tuple[int, int]]] = {}
    for finding in findings:
        if finding.kind == KIND_EXPOSED_SECRET and finding.file and finding.line:
            spans.setdefault(finding.file, []).append((finding.line, finding.end_line or finding.line))
    for rel, ranges in spans.items():
        path = (root / rel).resolve()
        if not path.is_relative_to(root):
            raise ValueError("finding names a file outside the folder")
        lines = path.read_bytes().split(b"\n")  # Gitleaks counts lines by "\n"
        for first, last in ranges:
            for index in range(first - 1, min(last, len(lines))):
                ending = b"\r" if lines[index].endswith(b"\r") else b""
                lines[index] = HIDDEN_LINE.encode("utf-8") + ending
        path.write_bytes(b"\n".join(lines))
