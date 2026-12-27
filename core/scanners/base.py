"""Shared result types and the scanner interface.

Every scanner returns one ScanResult. The verdict code reads only this type,
so adding a scanner means writing one adapter that fills it in.
"""

from __future__ import annotations

import subprocess
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path

# Finding kinds. The verdict code decides labels from these, never from raw scanner text.
KIND_MALICIOUS_PACKAGE = "malicious_package"  # advisory marks the package as malicious (OSV MAL-*)
KIND_DOWNLOAD_AND_RUN = "download_and_run"  # downloads code and runs it
KIND_DATA_EXFILTRATION = "data_exfiltration"  # sends local data to an outside host
KIND_CREDENTIAL_ACCESS = "credential_access"  # reads keys or credential files
KIND_INSTALL_SCRIPT = "install_script"  # runs code automatically on install
KIND_VULNERABLE_DEPENDENCY = "vulnerable_dependency"  # known vulnerability in a library
KIND_PROMPT_INJECTION = "prompt_injection"  # text that tries to override the agent's instructions
KIND_OTHER = "other"

SEVERITIES = ("LOW", "MEDIUM", "HIGH", "CRITICAL", "UNKNOWN")

# Scanner status values.
STATUS_OK = "ok"
STATUS_ERROR = "error"
STATUS_TIMEOUT = "timeout"


@dataclass(frozen=True)
class Finding:
    scanner: str
    rule_id: str
    severity: str
    kind: str
    message: str
    file: str | None = None
    line: int | None = None
    # Scanner's own confidence in 0..1, or None when the scanner gave none.
    confidence: float | None = None


@dataclass(frozen=True)
class Gap:
    """Something the scanner did not fully cover, with the reason it gave."""

    item: str
    reason: str


@dataclass
class Coverage:
    scanned: list[str] = field(default_factory=list)
    gaps: list[Gap] = field(default_factory=list)
    complete: bool = False


@dataclass
class ScanResult:
    scanner: str
    status: str
    version: str | None = None
    exit_code: int | None = None
    duration_seconds: float = 0.0
    command: list[str] = field(default_factory=list)
    findings: list[Finding] = field(default_factory=list)
    coverage: Coverage = field(default_factory=Coverage)
    error: str | None = None


@dataclass(frozen=True)
class CommandOutput:
    returncode: int | None
    stdout: str
    stderr: str
    duration_seconds: float
    timed_out: bool = False
    not_found: bool = False


def run_command(args: list[str], timeout: float, cwd: Path | None = None) -> CommandOutput:
    """Run a program without a shell. Only stdout is returned as data; stderr is kept apart."""
    started = time.monotonic()
    try:
        proc = subprocess.run(
            args,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            cwd=str(cwd) if cwd else None,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        return CommandOutput(
            returncode=None,
            stdout=_as_text(exc.stdout),
            stderr=_as_text(exc.stderr),
            duration_seconds=time.monotonic() - started,
            timed_out=True,
        )
    except FileNotFoundError:
        return CommandOutput(
            returncode=None,
            stdout="",
            stderr=f"program not found: {args[0]}",
            duration_seconds=time.monotonic() - started,
            not_found=True,
        )
    return CommandOutput(
        returncode=proc.returncode,
        stdout=proc.stdout,
        stderr=proc.stderr,
        duration_seconds=time.monotonic() - started,
    )


def _as_text(value: bytes | str | None) -> str:
    if value is None:
        return ""
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return value


class Scanner(ABC):
    """A scanner runs once on a local target directory and never executes the target."""

    name: str = "scanner"

    @abstractmethod
    def run(self, target: Path, timeout: float) -> ScanResult:
        """Scan target and return a ScanResult. Must not raise for scanner failures."""
