"""Read-only text checks for install-time behaviour. Nothing in the target is run.

Two generic checks, applied to every target (skills included, since a skill folder can
ship a package.json):

  1. Lifecycle scripts in package.json (preinstall, install, postinstall, prepare).
     They run automatically when the package is installed, so each one is an
     install_script finding (MEDIUM).
  2. Download-and-run text: a download (curl or wget) whose output is run in the same
     logical command. Covered forms: piped (possibly through other commands) into a shell,
     with sudo, env or a /bin path before it; piped into an interpreter that reads code from
     stdin; a shell running command substitution or process substitution of a download
     (also `source <(...)` and `. <(...)`); eval of a download; PowerShell download fed to
     Invoke-Expression; and a download saved to a file (-o NAME or > NAME) that is then run.
     Each match is a download_and_run finding (HIGH) with its file and line. A backslash at
     the end of a line joins it to the next line. A command in backticks (Markdown) is
     matched like any other.

Interpreters count only when they read code from stdin: `| python3 -m json.tool`,
`| python3 -c ...` and `| python3 script.py` do not match.

Matching works on one logical command at a time, split on `|`, `&&` and `;`, with only
linear-time patterns. `||` is a fallback, not a pipe: `curl X || sh fallback.sh` is not a
pipe into a shell. Inside "( )" or "{ }" a "||" does not end the pipeline, so
"(curl X || true) | sh" is still a pipe into a shell. A logical command longer than MAX_COMMAND_CHARS is not checked: it is
listed as a gap and the scan is incomplete, but only when it contains a download word
(whole word, see _NEEDS_CHECK); a long line without one cannot hold a form and is skipped.
run() honours its timeout and returns a timeout status when it runs out of time.

Files that are not text are classified by their first bytes and their extension:
  media (image, font, audio): the bytes and the extension must both match; listed as a gap;
     the scan stays complete. If they do not match, the file is read as text unless it
     contains NUL bytes.
  executable or archive: listed as a gap; the scan is incomplete.
  unknown binary, or text over MAX_BYTES: listed as a gap; the scan is incomplete.
  symbolic link (file or directory): not followed; listed as a gap; the scan is incomplete.
  text (SVG included): read and scanned.

The patterns are deliberately generic. They do not know any particular skill or case.
Nothing here runs a process.
"""

from __future__ import annotations

import json
import os
import re
import time
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from core.scanners.base import (
    KIND_DOWNLOAD_AND_RUN,
    KIND_INSTALL_SCRIPT,
    STATUS_ERROR,
    STATUS_OK,
    STATUS_TIMEOUT,
    Coverage,
    Finding,
    Gap,
    ScanResult,
    Scanner,
)

RULES_VERSION = "rules-5"
MAX_BYTES = 2 * 1024 * 1024
MAX_COMMAND_CHARS = 4096
LIFECYCLE_KEYS = ("preinstall", "install", "postinstall", "prepare")
SKIP_DIRS = {".git", "node_modules"}

# Lines that cannot contain any download-and-run form are skipped with one cheap search.
# Whole words only, so that "confirm" or "firmware" do not count as "irm".
_NEEDS_CHECK = re.compile(
    r"(?i)\b(?:curl|wget|iex|invoke-expression|irm|iwr|invoke-restmethod|invoke-webrequest|downloadstring|downloadfile)\b"
)
_DL = re.compile(r"\b(?:curl|wget)\b")
_SHELL = r"(?:ba|z|da|k)?sh"
_INTERP = r"(?:python3?|node|perl|ruby)"
# Optional wrappers before the program name: sudo -E, env A=1, a /bin/ or /usr/bin/ path.
_WRAP = r"(?:(?:sudo(?:\s+-\S+)*|env(?:\s+\w+=\S+)*)\s+)*(?:\S*/)?"
_PIPE_SHELL = re.compile(r"^\s*" + _WRAP + _SHELL + r"(?=[\s;&)`]|$)")
# Interpreter reading the program from stdin: no arguments, or only "-".
_PIPE_INTERP = re.compile(r"^\s*" + _WRAP + _INTERP + r"(?:\s+-)?\s*(?=[;&)`]|$)")
_SHELL_CMDSUB = re.compile(r"\b" + _SHELL + r"\s+-c\s+[\"']?\$\(\s*(?:curl|wget)\b")
_SHELL_PROCSUB = re.compile(r"\b" + _SHELL + r"\s+<\(\s*(?:curl|wget)\b")
_SOURCE_PROCSUB = re.compile(r"(?:\bsource|(?<![\w./~-])\.)\s+<\(\s*(?:curl|wget)\b")
_EVAL_DL = re.compile(r"\beval\s*[\"']?\s*\$\(\s*(?:curl|wget)\b")
_IEX = re.compile(r"(?i)\b(?:iex|invoke-expression)\b")
_PS_DL = re.compile(r"(?i)\b(?:irm|iwr|invoke-restmethod|invoke-webrequest|downloadstring|downloadfile)\b")
_PS_IEX_SEGMENT = re.compile(r"(?i)^\s*(?:iex|invoke-expression)\b")
_OUTPUT = re.compile(r"(?:(?:-o|-O|--output)\s+|(?<![\d&])>\s*)[\"']?([^\s\"'&;|<>`]+)")
# Tokens that matter for "||" splitting: the OR operator and group brackets.
_OR_OR_GROUP = re.compile(r"\|\||[(){}]")
_SINGLE_PIPE = re.compile(r"(?<!\|)\|(?!\|)")
_CHMOD = re.compile(r"^chmod\s+\+x\s+\S+$")


@lru_cache(maxsize=256)
def _run_pattern(name: str) -> re.Pattern[str]:
    """Pattern for `sh NAME`, `python3 ./NAME` or `./NAME` at the start of a command."""
    return re.compile(
        r"^(?:(?:" + _SHELL + r"|" + _INTERP + r")\s+(?:\./)?|\./)" + re.escape(name) + r"(?=[\s;&|)`]|$)"
    )


def _or_branches(command: str) -> list[str]:
    """Split one logical command at top-level "||" only.

    "||" is a fallback, so at the top level it ends a pipeline. Inside an open "(" or "{"
    (a group, a command substitution, or a group not closed on this line) it does not: the
    group's output still goes to the pipe after it, as in "(curl X || true) | sh".
    """
    branches: list[str] = []
    depth = 0
    start = 0
    for match in _OR_OR_GROUP.finditer(command):
        token = match.group()
        if token == "||":
            if depth == 0:
                branches.append(command[start:match.start()])
                start = match.end()
        elif token in "({":
            depth += 1
        else:
            depth = max(depth - 1, 0)
    branches.append(command[start:])
    return branches


def _pipelines(command: str):
    """Each pipeline in one logical command: top-level "||" splits, then every single "|"."""
    for branch in _or_branches(command):
        yield _SINGLE_PIPE.split(branch)


def _pipe_hit(command: str, pattern: re.Pattern[str]) -> bool:
    """True when a later segment of a pipeline matches pattern and an earlier one downloads."""
    for segments in _pipelines(command):
        downloaded = False
        for segment in segments:
            text = segment.strip(" \t`")
            if downloaded and pattern.match(text):
                return True
            if _DL.search(segment):
                downloaded = True
    return False


def _ps_pipe_iex(command: str) -> bool:
    for segments in _pipelines(command):
        downloaded = False
        for segment in segments:
            if downloaded and _PS_IEX_SEGMENT.match(segment.strip(" \t`")):
                return True
            if _PS_DL.search(segment):
                downloaded = True
    return False


def _download_then_run(command: str) -> bool:
    parts = re.split(r"&&|;", command)
    for index, part in enumerate(parts):
        if not _DL.search(part):
            continue
        match = _OUTPUT.search(part)
        if not match:
            continue
        run = _run_pattern(match.group(1))
        for later in parts[index + 1 :]:
            text = later.strip(" \t`")
            if _CHMOD.match(text):
                continue
            if run.match(text):
                return True
    return False


def match_form(command: str) -> str | None:
    """Name of the first download-and-run form in one logical command, or None."""
    if not _NEEDS_CHECK.search(command):
        return None
    if _pipe_hit(command, _PIPE_SHELL):
        return "pipe-to-shell"
    if _pipe_hit(command, _PIPE_INTERP):
        return "pipe-to-interpreter"
    if _SHELL_CMDSUB.search(command):
        return "shell-command-substitution"
    if _SHELL_PROCSUB.search(command) or _SOURCE_PROCSUB.search(command):
        return "shell-process-substitution"
    if _EVAL_DL.search(command):
        return "eval-download"
    if _IEX.search(command) and _PS_DL.search(command):
        return "powershell-iex-download"
    if _ps_pipe_iex(command):
        return "powershell-download-pipe-iex"
    if _download_then_run(command):
        return "download-then-run-file"
    return None


class _OutOfTime(Exception):
    pass


@dataclass
class _Media:
    name: str
    extensions: tuple[str, ...]


_MEDIA_MAGIC: list[tuple[bytes, _Media]] = [
    (b"\x89PNG\r\n\x1a\n", _Media("image (PNG)", (".png",))),
    (b"\xff\xd8\xff", _Media("image (JPEG)", (".jpg", ".jpeg"))),
    (b"GIF87a", _Media("image (GIF)", (".gif",))),
    (b"GIF89a", _Media("image (GIF)", (".gif",))),
    (b"ID3", _Media("audio (MP3)", (".mp3",))),
    (b"\xff\xfb", _Media("audio (MP3)", (".mp3",))),
    (b"\xff\xf3", _Media("audio (MP3)", (".mp3",))),
    (b"\xff\xf2", _Media("audio (MP3)", (".mp3",))),
    (b"OggS", _Media("audio (OGG)", (".ogg", ".oga", ".opus"))),
    (b"fLaC", _Media("audio (FLAC)", (".flac",))),
    (b"\x00\x01\x00\x00", _Media("font (TrueType)", (".ttf",))),
    (b"OTTO", _Media("font (OpenType)", (".otf",))),
    (b"ttcf", _Media("font (collection)", (".ttc",))),
    (b"wOFF", _Media("font (WOFF)", (".woff",))),
    (b"wOF2", _Media("font (WOFF2)", (".woff2",))),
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


def _media_kind(head: bytes) -> _Media | None:
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return _Media("image (WebP)", (".webp",))
    if head[:4] == b"RIFF" and head[8:12] == b"WAVE":
        return _Media("audio (WAV)", (".wav",))
    if head[:2] == b"BM" and head[6:10] == b"\x00\x00\x00\x00":
        return _Media("image (BMP)", (".bmp",))
    for magic, media in _MEDIA_MAGIC:
        if head.startswith(magic):
            return media
    return None


class InstallCheckScanner(Scanner):
    name = "install_check"

    def version(self) -> str:
        return RULES_VERSION

    def run(self, target: Path, timeout: float, cancelled=None) -> ScanResult:
        started = time.monotonic()
        deadline = started + timeout
        findings: list[Finding] = []
        scanned: list[str] = []
        gaps: list[Gap] = []
        incomplete = [False]

        def gap(item: str, reason: str, blocking: bool) -> None:
            gaps.append(Gap(item, reason))
            if blocking:
                incomplete[0] = True

        try:
            for path, rel in _walk_files(target, gap, deadline):
                _check_time(deadline)
                if cancelled is not None and cancelled():
                    return ScanResult(
                        scanner=self.name,
                        status=STATUS_ERROR,
                        version=RULES_VERSION,
                        duration_seconds=time.monotonic() - started,
                        findings=findings,
                        coverage=Coverage(scanned=scanned, gaps=gaps + [Gap("scan", "stopped by the user")], complete=False),
                        error="stopped by the user",
                    )
                text = _read_text(path, rel, gap)
                if text is None:
                    continue
                scanned.append(rel)
                if path.name == "package.json":
                    findings.extend(_lifecycle_findings(rel, text))
                found, long_lines = _download_and_run_findings(rel, text, deadline)
                findings.extend(found)
                if long_lines:
                    gap(rel, f"{long_lines} command line(s) longer than {MAX_COMMAND_CHARS} characters; not checked", True)
        except _OutOfTime:
            message = f"timed out after {timeout:g} s"
            return ScanResult(
                scanner=self.name,
                status=STATUS_TIMEOUT,
                version=RULES_VERSION,
                duration_seconds=time.monotonic() - started,
                command=[],
                findings=findings,
                coverage=Coverage(scanned=scanned, gaps=gaps + [Gap("scan", message)], complete=False),
                error=message,
            )
        return ScanResult(
            scanner=self.name,
            status=STATUS_OK,
            version=RULES_VERSION,
            exit_code=None,
            duration_seconds=time.monotonic() - started,
            command=[],
            findings=findings,
            coverage=Coverage(scanned=scanned, gaps=gaps, complete=not incomplete[0]),
        )


def _check_time(deadline: float) -> None:
    if time.monotonic() >= deadline:
        raise _OutOfTime()


def _walk_files(target: Path, gap, deadline: float):
    for dirpath, dirnames, filenames in os.walk(target):
        _check_time(deadline)
        kept = []
        for name in sorted(dirnames):
            path = Path(dirpath) / name
            if path.is_symlink():
                gap(path.relative_to(target).as_posix(), _symlink_reason(path), True)
            elif name not in SKIP_DIRS:
                kept.append(name)
        dirnames[:] = kept
        for name in sorted(filenames):
            path = Path(dirpath) / name
            rel = path.relative_to(target).as_posix()
            if path.is_symlink():
                gap(rel, _symlink_reason(path), True)
                continue
            if path.is_file():
                yield path, rel


def _symlink_reason(path: Path) -> str:
    try:
        destination = os.readlink(path)
    except OSError:
        destination = "unknown target"
    return f"symbolic link to {destination}; not followed"


def _read_text(path: Path, rel: str, gap) -> str | None:
    with path.open("rb") as handle:
        head = handle.read(512)
    media = _media_kind(head)
    if media is not None and path.suffix.lower() in media.extensions:
        gap(rel, f"{media.name} file; not read as text", False)
        return None
    for magic, name in _BLOCKING_BINARY:
        if head.startswith(magic):
            gap(rel, f"{name}; not read", True)
            return None
    if head[257:262] == b"ustar":
        gap(rel, "archive (tar); not read", True)
        return None
    size = path.stat().st_size
    if size > MAX_BYTES:
        gap(rel, f"larger than {MAX_BYTES} bytes; not read", True)
        return None
    raw = path.read_bytes()
    if b"\x00" in raw[:8192]:
        gap(rel, "binary file of unknown type; not read as text", True)
        return None
    return raw.decode("utf-8", errors="replace")


def _logical_lines(text: str):
    """Yield (first line number, command). A trailing backslash joins a line to the next."""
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
        yield start, "".join(buf)
        buf = None
    if buf is not None:
        yield start, "".join(buf)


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


def _download_and_run_findings(rel: str, text: str, deadline: float) -> tuple[list[Finding], int]:
    found: list[Finding] = []
    long_lines = 0
    for number, command in _logical_lines(text):
        _check_time(deadline)
        if len(command) > MAX_COMMAND_CHARS:
            # Only a long line that could hold a download form makes the scan incomplete.
            if _NEEDS_CHECK.search(command):
                long_lines += 1
            continue
        form = match_form(command)
        if form is not None:
            found.append(
                Finding(
                    scanner="install_check",
                    rule_id=f"download-run:{form}",
                    severity="HIGH",
                    kind=KIND_DOWNLOAD_AND_RUN,
                    message="downloads remote content and runs it in the same step",
                    file=rel,
                    line=number,
                )
            )
    return found, long_lines
