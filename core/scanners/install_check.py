"""Read-only text checks for install-time behaviour. Nothing in the target is run.

Two generic checks, applied to every target (skills included, since a skill folder can
ship a package.json):

  1. Lifecycle scripts in package.json (preinstall, install, postinstall, prepare).
     They run automatically when the package is installed, so each one is an
     install_script finding (MEDIUM).
  2. Download-and-run text in any readable text file: a download tool piped into a shell or
     interpreter, an eval of a download, or a PowerShell download fed to Invoke-Expression.
     Each match is a download_and_run finding (HIGH) with its file and line.

The patterns are deliberately generic. They do not know any particular skill or case.
Files that cannot be read as text (binary, or larger than MAX_BYTES) are listed as gaps,
which makes the scan incomplete rather than clean.
"""

from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path

from core.scanners.base import (
    KIND_DOWNLOAD_AND_RUN,
    KIND_INSTALL_SCRIPT,
    STATUS_OK,
    Coverage,
    Finding,
    Gap,
    ScanResult,
    Scanner,
)

RULES_VERSION = "rules-1"
MAX_BYTES = 256 * 1024
LIFECYCLE_KEYS = ("preinstall", "install", "postinstall", "prepare")
SKIP_DIRS = {".git", "node_modules"}

_DOWNLOAD = r"(?:curl|wget)\b"
DOWNLOAD_AND_RUN_PATTERNS = [
    # curl ... | sh, wget -qO- ... | bash, curl ... | python3
    re.compile(_DOWNLOAD + r"[^\n|]*\|\s*(?:sudo\s+)?(?:ba|z|da|k)?sh\b"),
    re.compile(_DOWNLOAD + r"[^\n|]*\|\s*(?:sudo\s+)?(?:python3?|node|perl|ruby)\b"),
    # eval "$(curl ...)" and eval $(curl ...)
    re.compile(r"\beval\s*[\"']?\s*\$\(\s*" + _DOWNLOAD),
    # PowerShell: iex (irm ...), Invoke-Expression (New-Object Net.WebClient).DownloadString(...)
    re.compile(r"(?i)\b(?:iex|invoke-expression)\b[^\n]*(?:downloadstring|downloadfile|\birm\b|invoke-restmethod|\biwr\b|invoke-webrequest)"),
    # PowerShell: irm ... | iex
    re.compile(r"(?i)\b(?:irm|iwr|invoke-restmethod|invoke-webrequest)\b[^\n|]*\|\s*(?:iex|invoke-expression)\b"),
]


class InstallCheckScanner(Scanner):
    name = "install_check"

    def version(self) -> str:
        return RULES_VERSION

    def run(self, target: Path, timeout: float) -> ScanResult:
        started = time.monotonic()
        findings: list[Finding] = []
        scanned: list[str] = []
        gaps: list[Gap] = []
        for path in _walk_files(target, gaps):
            rel = path.relative_to(target).as_posix()
            text = _read_text(path, rel, gaps)
            if text is None:
                continue
            scanned.append(rel)
            if path.name == "package.json":
                findings.extend(_lifecycle_findings(rel, text))
            findings.extend(_download_and_run_findings(rel, text))
        complete = not gaps
        return ScanResult(
            scanner=self.name,
            status=STATUS_OK,
            version=RULES_VERSION,
            exit_code=None,
            duration_seconds=time.monotonic() - started,
            command=[],
            findings=findings,
            coverage=Coverage(scanned=scanned, gaps=gaps, complete=complete),
        )


def _walk_files(target: Path, gaps: list[Gap]):
    for dirpath, dirnames, filenames in os.walk(target):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
        for name in sorted(filenames):
            path = Path(dirpath) / name
            rel = path.relative_to(target).as_posix()
            if path.is_symlink():
                gaps.append(Gap(rel, "symbolic link not followed"))
                continue
            if path.is_file():
                yield path


def _read_text(path: Path, rel: str, gaps: list[Gap]) -> str | None:
    size = path.stat().st_size
    if size > MAX_BYTES:
        gaps.append(Gap(rel, f"larger than {MAX_BYTES} bytes; not read"))
        return None
    raw = path.read_bytes()
    if b"\x00" in raw[:8192]:
        gaps.append(Gap(rel, "binary file; not read as text"))
        return None
    return raw.decode("utf-8", errors="replace")


def _lifecycle_findings(rel: str, text: str) -> list[Finding]:
    try:
        data = json.loads(text)
    except ValueError:
        return []
    scripts = data.get("scripts") if isinstance(data, dict) else None
    if not isinstance(scripts, dict):
        return []
    lines = text.splitlines()
    found: list[Finding] = []
    for key in LIFECYCLE_KEYS:
        if key not in scripts:
            continue
        line = next((i for i, ln in enumerate(lines, 1) if f'"{key}"' in ln), None)
        found.append(
            Finding(
                scanner="install_check",
                rule_id=f"install:{key}",
                severity="MEDIUM",
                kind=KIND_INSTALL_SCRIPT,
                message=f"package.json runs '{key}' automatically on install",
                file=rel,
                line=line,
            )
        )
    return found


def _download_and_run_findings(rel: str, text: str) -> list[Finding]:
    found: list[Finding] = []
    for number, line in enumerate(text.splitlines(), 1):
        for index, pattern in enumerate(DOWNLOAD_AND_RUN_PATTERNS, 1):
            if pattern.search(line):
                found.append(
                    Finding(
                        scanner="install_check",
                        rule_id=f"download-run:{index}",
                        severity="HIGH",
                        kind=KIND_DOWNLOAD_AND_RUN,
                        message="downloads remote content and runs it in the same step",
                        file=rel,
                        line=number,
                    )
                )
                break
    return found
