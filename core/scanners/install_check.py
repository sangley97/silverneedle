"""Read-only text checks for install-time behaviour. Nothing in the target is run.

Two generic checks, applied to every target (skills included, since a skill folder can
ship a package.json):

  1. Lifecycle scripts in package.json (preinstall, install, postinstall, prepare).
     They run automatically when the package is installed, so each one is an
     install_script finding (MEDIUM).
  2. Download-and-run text: a download (curl or wget) whose output is run in the same
     step. Covered forms: piped into a shell (also with sudo, env or a /bin path), piped
     into an interpreter that reads code from stdin, a shell running command substitution
     or process substitution of a download, eval of a download, PowerShell download fed to
     Invoke-Expression, and a download saved to a file that is then run. Each match is a
     download_and_run finding (HIGH) with its file and line. Line continuations (a trailing
     backslash) are joined first, so a command wrapped over several lines is one match.

Interpreters count only when they read code from stdin: `| python3 -m json.tool`,
`| python3 -c ...` and `| python3 script.py` do not match.

Files that are not text are classified by their first bytes:
  media (image, font, audio)            listed as a gap; the scan stays complete
  executable or archive, unknown binary listed as a gap; the scan is incomplete
  text (SVG included)                   read and scanned

The patterns are deliberately generic. They do not know any particular skill or case.
Text files larger than MAX_BYTES are listed as incomplete. Nothing here runs a process.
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

RULES_VERSION = "rules-2"
MAX_BYTES = 2 * 1024 * 1024
LIFECYCLE_KEYS = ("preinstall", "install", "postinstall", "prepare")
SKIP_DIRS = {".git", "node_modules"}

_D = r"(?:curl|wget)\b"
_SHELL = r"(?:ba|z|da|k)?sh"
# Optional wrappers before the program name: sudo -E, env A=1, a /bin/ or /usr/bin/ path.
_WRAP = r"(?:(?:sudo(?:\s+-\S+)*|env(?:\s+\w+=\S+)*)\s+)*(?:\S*/)?"
_END = r"(?=\s|$|[;&)])"

DOWNLOAD_AND_RUN_PATTERNS: dict[str, re.Pattern[str]] = {
    "pipe-to-shell": re.compile(_D + r"[^|]*\|\s*" + _WRAP + _SHELL + _END),
    # Interpreter reading the program from stdin: no arguments, or only "-".
    "pipe-to-interpreter": re.compile(
        _D + r"[^|]*\|\s*" + _WRAP + r"(?:python3?|node|perl|ruby)(?:\s+-)?\s*(?:$|[;&)])"
    ),
    "shell-command-substitution": re.compile(r"\b" + _SHELL + r"\s+-c\s+[\"']?\$\(\s*" + _D),
    "shell-process-substitution": re.compile(r"\b" + _SHELL + r"\s+<\(\s*" + _D),
    "eval-download": re.compile(r"\beval\s*[\"']?\s*\$\(\s*" + _D),
    "powershell-iex-download": re.compile(
        r"(?i)\b(?:iex|invoke-expression)\b[^\n]*(?:downloadstring|downloadfile|\birm\b|invoke-restmethod|\biwr\b|invoke-webrequest)"
    ),
    "powershell-download-pipe-iex": re.compile(
        r"(?i)\b(?:irm|iwr|invoke-restmethod|invoke-webrequest)\b[^|]*\|\s*(?:iex|invoke-expression)\b"
    ),
    # curl -o NAME URL && [chmod +x NAME &&] sh NAME   (or ./NAME, or python3 NAME)
    "download-then-run-file": re.compile(
        _D + r"[^\n]*?(?:-o|-O|--output)\s+(?P<f>[^\s\"'&;|]+)[^\n]*?(?:&&|;)\s*"
        r"(?:chmod\s+\+x\s+\S+\s*(?:&&|;)\s*)?"
        r"(?:(?:" + _SHELL + r"|python3?|node|perl|ruby)\s+(?:\./)?|\./)(?P=f)" + _END
    ),
}

_MEDIA = [
    (b"\x89PNG\r\n\x1a\n", "image (PNG)"),
    (b"\xff\xd8\xff", "image (JPEG)"),
    (b"GIF87a", "image (GIF)"),
    (b"GIF89a", "image (GIF)"),
    (b"BM", "image (BMP)"),  # checked with the reserved bytes below
    (b"ID3", "audio (MP3)"),
    (b"\xff\xfb", "audio (MP3)"),
    (b"\xff\xf3", "audio (MP3)"),
    (b"\xff\xf2", "audio (MP3)"),
    (b"OggS", "audio (OGG)"),
    (b"fLaC", "audio (FLAC)"),
    (b"\x00\x01\x00\x00", "font (TrueType)"),
    (b"OTTO", "font (OpenType)"),
    (b"ttcf", "font (collection)"),
    (b"wOFF", "font (WOFF)"),
    (b"wOF2", "font (WOFF2)"),
]
_BLOCKING_BINARY = [
    (b"\x7fELF", "executable (ELF)"),
    (b"MZ", "executable (Windows PE)"),
    (b"\xfe\xed\xfa\xce", "executable (Mach-O)"),
    (b"\xfe\xed\xfa\xcf", "executable (Mach-O)"),
    (b"\xce\xfa\xed\xfe", "executable (Mach-O)"),
    (b"\xcf\xfa\xed\xfe", "executable (Mach-O)"),
    (b"\xca\xfe\xba\xbe", "executable (Mach-O universal or Java class)"),
    (b"PK\x03\x04", "archive (ZIP)"),
    (b"\x1f\x8b", "archive (gzip)"),
    (b"BZh", "archive (bzip2)"),
    (b"\xfd7zXZ\x00", "archive (xz)"),
    (b"7z\xbc\xaf\x27\x1c", "archive (7z)"),
    (b"Rar!\x1a\x07", "archive (RAR)"),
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
        incomplete = False
        for path in _walk_files(target, gaps):
            rel = path.relative_to(target).as_posix()
            text, blocking = _read_text(path, rel, gaps)
            incomplete = incomplete or blocking
            if text is None:
                continue
            scanned.append(rel)
            if path.name == "package.json":
                findings.extend(_lifecycle_findings(rel, text))
            findings.extend(_download_and_run_findings(rel, text))
        return ScanResult(
            scanner=self.name,
            status=STATUS_OK,
            version=RULES_VERSION,
            exit_code=None,
            duration_seconds=time.monotonic() - started,
            command=[],
            findings=findings,
            coverage=Coverage(scanned=scanned, gaps=gaps, complete=not incomplete),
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


def _read_text(path: Path, rel: str, gaps: list[Gap]) -> tuple[str | None, bool]:
    """Return (text or None, blocking). blocking means the scan cannot be called complete."""
    with path.open("rb") as handle:
        head = handle.read(512)
    for magic, name in _MEDIA:
        if head.startswith(magic) and (name != "image (BMP)" or head[6:10] == b"\x00\x00\x00\x00"):
            gaps.append(Gap(rel, f"{name} file; not read as text"))
            return None, False
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        gaps.append(Gap(rel, "image (WebP) file; not read as text"))
        return None, False
    if head[:4] == b"RIFF" and head[8:12] == b"WAVE":
        gaps.append(Gap(rel, "audio (WAV) file; not read as text"))
        return None, False
    for magic, name in _BLOCKING_BINARY:
        if head.startswith(magic):
            gaps.append(Gap(rel, f"{name}; not read"))
            return None, True
    if head[257:262] == b"ustar":
        gaps.append(Gap(rel, "archive (tar); not read"))
        return None, True
    size = path.stat().st_size
    if size > MAX_BYTES:
        gaps.append(Gap(rel, f"larger than {MAX_BYTES} bytes; not read"))
        return None, True
    raw = path.read_bytes()
    if b"\x00" in raw[:8192]:
        gaps.append(Gap(rel, "binary file of unknown type; not read as text"))
        return None, True
    return raw.decode("utf-8", errors="replace"), False


def _logical_lines(text: str) -> list[tuple[int, str]]:
    """Join lines that end with a backslash. Each joined command keeps its first line number."""
    out: list[tuple[int, str]] = []
    buf: list[str] | None = None
    start = 0
    for number, raw in enumerate(text.splitlines(), 1):
        if buf is None:
            start = number
            buf = []
        stripped = raw.rstrip()
        if stripped.endswith("\\"):
            buf.append(stripped[:-1] + " ")
            continue
        buf.append(raw)
        out.append((start, "".join(buf)))
        buf = None
    if buf is not None:
        out.append((start, "".join(buf)))
    return out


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
    for number, command in _logical_lines(text):
        for name, pattern in DOWNLOAD_AND_RUN_PATTERNS.items():
            if pattern.search(command):
                found.append(
                    Finding(
                        scanner="install_check",
                        rule_id=f"download-run:{name}",
                        severity="HIGH",
                        kind=KIND_DOWNLOAD_AND_RUN,
                        message="downloads remote content and runs it in the same step",
                        file=rel,
                        line=number,
                    )
                )
                break
    return found
