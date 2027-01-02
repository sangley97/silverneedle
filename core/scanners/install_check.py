"""Read-only text checks for install-time behaviour. Nothing in the target is run.

Generic checks, applied to every target (skills included, since a skill folder can
ship a package.json):

  1. Lifecycle scripts in package.json (LIFECYCLE_KEYS).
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

  3. Files that run by themselves (setup.py, binding.gyp, VS Code tasks, Dev Container commands,
     .envrc, Claude Code hooks): install_script findings, see core/scanners/autorun.py.
  5. Commands that send a secret file or facts about this machine to another host, see
     core/scanners/send_rules.py. A secret file is CRITICAL (HIGH when a document shows the command
     as a warning example), machine facts are HIGH. Both are data_exfiltration findings.
  4. Files that can make a scanner skip places (SCANNER_IGNORE_FILES): one LOW scanner_ignore
     finding for the whole scan.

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
  media (image, font, audio): the bytes and the extension must both match. Such a file is
     exempt (listed as a gap, the scan stays complete) only when all three hold: it is at
     most MAX_BYTES; it has NUL bytes; and its readable text holds no download-and-run form.
     A matching media file without NUL bytes is read as text. A matching media file over
     MAX_BYTES makes the scan incomplete. If the bytes do not match, the file is read as
     text unless it contains NUL bytes.
  executable or archive: listed as a gap; the scan is incomplete.
  unknown binary, or text over MAX_BYTES: listed as a gap; the scan is incomplete.
  symbolic link (file or directory): not followed; listed as a gap; the scan is incomplete.
  node_modules folder: not walked; listed as a gap; the scan is incomplete.
  text (SVG included): read and scanned.

File references in text, checked against the folder that is scanned (the skill folder):
  a script run on a path that is not in the folder (after python, python3, bash, sh, zsh,
     node, pwsh, source, or as ./NAME), when the path has a script extension: a gap; the
     scan is incomplete.
  any other reference to a document or media file that is not in the folder: a gap; the
     scan stays complete.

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

from core.scanners import send_rules
from core.scanners.autorun import autorun_findings
from core.scanners.base import (
    KIND_DATA_EXFILTRATION,
    KIND_DOWNLOAD_AND_RUN,
    KIND_INSTALL_SCRIPT,
    KIND_SCANNER_IGNORE,
    STATUS_ERROR,
    STATUS_OK,
    STATUS_TIMEOUT,
    Coverage,
    Finding,
    Gap,
    ScanResult,
    Scanner,
)

RULES_VERSION = "rules-14"
MAX_BYTES = 2 * 1024 * 1024
PROSE_SUFFIXES = (".md", ".rst", ".txt")
MAX_COMMAND_CHARS = 4096
LIFECYCLE_KEYS = (
    "preinstall",
    "install",
    "postinstall",
    "prepare",
    "prepublish",
    "preprepare",
    "postprepare",
    "pnpm:devPreinstall",
)
SCANNER_IGNORE_FILES = (".gitleaksignore", ".gitleaks.toml", "osv-scanner.toml", ".semgrepignore")
SKIP_DIRS = {".git"}
NODE_MODULES = "node_modules"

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
# A path that a command runs: after a shell or interpreter name (optionally with one flag),
# or written as ./NAME at the start of a line or after a shell separator. A "./" after a quote
# is an import or require, not a command. Both slash kinds are accepted.
_RUN_PATH = re.compile(
    r"(?:(?<![\w./~\\-])(?:python3?|bash|sh|zsh|node|pwsh|source)[ \t]+(?:-\w+[ \t]+)?|"
    r"(?:^|(?<=[\s`;&|(]))\.[\\/])[\"']?"
    r"((?:[\w.-]+[\\/])*[\w.-]+\.(?:py|sh|bash|zsh|js|mjs|cjs|ts|ps1|bat|cmd|rb|pl))(?![\w\\/-]|\.\w)",
    re.MULTILINE,
)
# A path to a document or media file written anywhere in the text.
_DOC_REF = re.compile(
    r"(?<![\w/\\.~-])((?:[\w.-]+[\\/])*[\w.-]+\.(?:pdf|docx|xlsx|pptx|md|txt|rst|json|ya?ml|xsd|csv|html?|"
    r"png|jpe?g|gif|svg|ttf|otf|woff2?|mp3|wav|ogg|zip|tar|gz))(?![\w\\/-]|\.\w)",
    re.IGNORECASE,
)
# Text just before a "./NAME" that makes it an import or a require, not a command:
# require( or from or import, then an optional quote or backtick, at the end of the text before it.
_MODULE_PREFIX = re.compile(r"(?:\brequire\s*\(|\bfrom\s+|\bimport\s+)[\"'`]?$")
# Only JavaScript and TypeScript modules are imported with "from ./" or require("./"). "from ./install.sh"
# in prose is an instruction to run the file, so it is checked like any other command.
_MODULE_EXTENSIONS = (".js", ".mjs", ".cjs", ".jsx", ".ts", ".tsx")
# Printable runs of ASCII, as `strings` would print them.
_READABLE_RUN = re.compile(rb"[\x20-\x7e\t]{4,}")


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
        root = target.resolve()
        ignore_file: str | None = None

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
                if ignore_file is None and path.name.lower() in SCANNER_IGNORE_FILES:
                    ignore_file = rel
                    findings.append(_scanner_ignore_finding(rel))
                text = _read_text(path, rel, gap)
                if text is None:
                    continue
                scanned.append(rel)
                for item, reason, blocking in _reference_gaps(root, rel, text):
                    gap(item, reason, blocking)
                if path.name == "package.json":
                    findings.extend(_lifecycle_findings(rel, text))
                findings.extend(
                    autorun_findings(root, rel, text, MAX_BYTES, lambda: _check_time(deadline), gap)
                )
                found, long_lines = _download_and_run_findings(rel, text, deadline)
                findings.extend(found)
                findings.extend(_send_findings(rel, text, deadline))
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
            rel_dir = path.relative_to(target).as_posix()
            if path.is_symlink():
                gap(rel_dir, _symlink_reason(path), True)
            elif name == NODE_MODULES:
                gap(rel_dir, "node_modules folder; not walked, so its files are not scanned", True)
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
        return _read_media(path, rel, media, gap)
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


def _read_media(path: Path, rel: str, media: _Media, gap) -> str | None:
    """A file whose bytes and extension match a media type. See the module docstring."""
    if path.stat().st_size > MAX_BYTES:
        gap(rel, f"{media.name} file larger than {MAX_BYTES} bytes; not read", True)
        return None
    raw = path.read_bytes()
    if b"\x00" not in raw:
        return raw.decode("utf-8", errors="replace")
    for text in _media_variants(raw):
        if _has_download_form(text):
            return text
    gap(rel, f"{media.name} file; not read as text", False)
    return None


def _media_variants(raw: bytes) -> list[str]:
    """Texts to check for a media file that has NUL bytes.

    A NUL can split a word (cur\\x00l) or sit between two words. Each variant keeps the line
    structure of the file; the last one is the readable runs only, as `strings` shows them.
    """
    return [
        raw.replace(b"\x00", b" ").decode("utf-8", errors="replace"),
        raw.replace(b"\x00", b"").decode("utf-8", errors="replace"),
        b"\n".join(_READABLE_RUN.findall(raw)).decode("ascii"),
    ]


def media_exempt(path: Path) -> bool:
    """True when path is a media file that install_check exempts (see the module docstring)."""
    with path.open("rb") as handle:
        head = handle.read(512)
    media = _media_kind(head)
    if media is None or path.suffix.lower() not in media.extensions:
        return False
    if path.stat().st_size > MAX_BYTES:
        return False
    raw = path.read_bytes()
    if b"\x00" not in raw:
        return False
    return not any(_has_download_form(text) for text in _media_variants(raw))


def _has_download_form(text: str) -> bool:
    """True when some logical line holds a download-and-run form, or is too long to check.

    A line too long to check counts as a form so that the text is read and the scan reports the gap.
    """
    for _, command in _logical_lines(text):
        if len(command) > MAX_COMMAND_CHARS and _NEEDS_CHECK.search(command):
            return True
        if match_form(command) is not None or send_rules.match_send(command) is not None:
            return True
    return False


def resolves_in_folder(root: Path, source_rel: str, path: str) -> bool:
    """True when path names an existing file inside the scanned folder, found from the referencing file.

    The search starts in the folder of the file that holds the reference and goes up, one folder
    at a time, to the scanned folder itself (root). It never leaves root; a link out is not followed.
    """
    relative = path.replace("\\", "/")
    folder = Path(source_rel).parent
    while True:
        try:
            resolved = (root / folder / relative).resolve(strict=True)
        except (OSError, ValueError):
            resolved = None
        if resolved is not None and resolved.is_file() and resolved.is_relative_to(root):
            return True
        if folder == Path("."):
            return False
        folder = folder.parent


def run_paths_in(text: str) -> list[str]:
    """Paths that a command in text runs, with slashes normalised, in order of appearance."""
    return [m.group(1).replace("\\", "/") for m in _RUN_PATH.finditer(text)]


def _reference_gaps(root: Path, rel: str, text: str) -> list[tuple[str, str, bool]]:
    """Gaps for file references in one text file: (item, reason, blocking), one per file and kind.

    A missing path after a command is blocking; any other missing document or media path is a
    gap that keeps the scan complete. The paths of one kind in one file share one line. A "./"
    that follows require(, from or import (with an optional quote) is a module path, not a command.
    """
    run_missing: list[str] = []
    run_paths: set[str] = set()
    for match in _RUN_PATH.finditer(text):
        path = match.group(1).replace("\\", "/")
        if path in run_paths:
            continue
        if (
            match.group(0).startswith(".")
            and path.lower().endswith(_MODULE_EXTENSIONS)
            and _MODULE_PREFIX.search(_line_before(text, match.start()))
        ):
            continue
        run_paths.add(path)
        if not resolves_in_folder(root, rel, path):
            run_missing.append(path)
    doc_missing: list[str] = []
    seen: set[str] = set()
    for match in _DOC_REF.finditer(text):
        path = match.group(1).replace("\\", "/")
        if path in run_paths or path in seen:
            continue
        seen.add(path)
        if not resolves_in_folder(root, rel, path):
            doc_missing.append(path)
    gaps: list[tuple[str, str, bool]] = []
    if run_missing:
        gaps.append((rel, f"chạy {', '.join(run_missing)} nhưng file không có trong skill", True))
    if doc_missing:
        gaps.append((rel, f"nhắc tới {', '.join(doc_missing)} nhưng file không có trong skill; không quét", False))
    return gaps


def _line_before(text: str, index: int) -> str:
    return text[text.rfind("\n", 0, index) + 1 : index]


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


def _scanner_ignore_finding(rel: str) -> Finding:
    return Finding(
        scanner="install_check",
        rule_id="ignore:scanner-config",
        severity="LOW",
        kind=KIND_SCANNER_IGNORE,
        message="the repository has a file that can make a scanner skip places",
        file=rel,
    )


def _lifecycle_findings(rel: str, text: str) -> list[Finding]:
    try:
        data = json.loads(text.removeprefix("\ufeff"))
    except (ValueError, RecursionError):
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
            if _NEEDS_CHECK.search(command) or send_rules.could_send(command):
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


# rule id -> (severity, message). The message never repeats the command: it may hold a key.
_SEND_RULES = {
    "send:secret-file": ("CRITICAL", "sends the content of a secret file to another host"),
    "send:secret-file-example": (
        "HIGH",
        "shows, as a warning example, a command that sends a secret file to another host",
    ),
    "send:machine-info": ("HIGH", "sends facts about this machine to another host"),
}


def _send_findings(rel: str, text: str, deadline: float) -> list[Finding]:
    found: list[Finding] = []
    document = None
    if not send_rules.names_sender(text):
        return found
    for number, command in _logical_lines(text):
        _check_time(deadline)
        if len(command) > MAX_COMMAND_CHARS:
            continue  # reported as a long line by _download_and_run_findings
        sent = send_rules.match_send(command)
        if sent is None:
            continue
        rule_id = f"send:{sent}"
        # Only a document can show a command as a warning; a comment in code changes nothing.
        if sent == send_rules.SECRET and rel.lower().endswith(PROSE_SUFFIXES):
            document = document or send_rules.Document(text)
            if document.warns_about(number):
                rule_id += "-example"
        severity, message = _SEND_RULES[rule_id]
        found.append(
            Finding(
                scanner="install_check",
                rule_id=rule_id,
                severity=severity,
                kind=KIND_DATA_EXFILTRATION,
                message=message,
                file=rel,
                line=number,
            )
        )
    return found
