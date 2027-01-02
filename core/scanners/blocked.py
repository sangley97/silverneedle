"""Files of the checkout that the antivirus on this machine refused to let the app read.

Windows reports this with two error codes (Microsoft "System Error Codes (0-499)"):
  225 ERROR_VIRUS_INFECTED  the operation did not complete because the file contains a virus or
                            potentially unwanted software
  226 ERROR_VIRUS_DELETED   the same, and the file has been removed from its location
Only these codes count. A file that is merely gone, locked or refused is never read as a virus.
"""

from __future__ import annotations

import errno
import os
import threading
from collections.abc import Callable
from pathlib import Path

from core.scanners.base import KIND_BLOCKED_BY_ANTIVIRUS, Finding

BLOCKED_WINERRORS = (225, 226)
BLOCKED_SENTENCE = "Phần mềm diệt virus trên máy đã chặn một file trong repo này. Không nên cài."


def windows_error_of(path: Path) -> int | None:
    """The Windows error code of opening and reading path, or None when that works or this is not Windows.

    open() goes through the C runtime, which turns these two codes into a plain "Invalid argument"
    and drops the code. Asking Windows directly keeps it. The antivirus may remove the file right
    after it answers, so this should be the first access to a file that was not read yet.
    """
    if os.name != "nt":
        return None
    import _winapi

    try:
        handle = _winapi.CreateFile(str(path), _winapi.GENERIC_READ, 7, 0, _winapi.OPEN_EXISTING, 0, 0)
        try:
            _winapi.ReadFile(handle, 1)
        finally:
            _winapi.CloseHandle(handle)
    except OSError as exc:
        return exc.winerror
    return None


def is_blocked(exc: OSError, path: Path | str | None = None) -> bool:
    """True when exc, or a second look at path, carries one of the two antivirus codes."""
    code = getattr(exc, "winerror", None)
    if code is not None:
        return code in BLOCKED_WINERRORS
    path = path if path is not None else exc.filename
    return exc.errno == errno.EINVAL and path is not None and windows_error_of(Path(path)) in BLOCKED_WINERRORS


def blocked_line(rel: str) -> str:
    """The sentence for one blocked file; rel is relative to the folder that was scanned, or "" when unknown."""
    return f"{BLOCKED_SENTENCE} File bị chặn: {rel}" if rel else BLOCKED_SENTENCE


def relative_to(root: Path, path: Path | str | None) -> str:
    """path relative to root with forward slashes; "" when it is not a path inside root."""
    if path is None:
        return ""
    try:
        return Path(os.path.abspath(path)).relative_to(os.path.abspath(root)).as_posix()
    except ValueError:
        return ""


class BlockedFiles:
    """The blocked files of one checkout, collected from every place that reads it. Safe to use from threads.

    A block is remembered when it is seen: after it the antivirus may remove the file, and a missing
    file alone says nothing.
    """

    def __init__(self, root: Path) -> None:
        self.root = Path(root)
        self._paths: dict[str, None] = {}
        self._lock = threading.Lock()

    def add(self, rel: str) -> None:
        with self._lock:
            self._paths[rel] = None

    def check(self, exc: OSError, path: Path | str | None = None) -> bool:
        """Record exc if it is an antivirus block, and say whether it was."""
        path = path if path is not None else exc.filename
        if not is_blocked(exc, path):
            return False
        self.add(relative_to(self.root, path))
        return True

    def paths(self) -> list[str]:
        """Blocked files in order of name. "" (a block with no known path) is listed only when it is the only one."""
        with self._lock:
            found = sorted(p for p in self._paths if p)
            return found or ([""] if self._paths else [])

    def probe(self, path: Path) -> bool:
        """Ask Windows for path and record a block. Any other failure is left to whoever reads it next."""
        if windows_error_of(path) not in BLOCKED_WINERRORS:
            return False
        self.add(relative_to(self.root, path))
        return True

    def sweep(self, each: Callable[[], None] = lambda: None) -> None:
        """Open every file once, so that a block is seen here and not only inside a scanner that hides it."""
        for dirpath, dirnames, filenames in os.walk(self.root, followlinks=False):
            dirnames[:] = sorted(d for d in dirnames if d != ".git" and not os.path.islink(os.path.join(dirpath, d)))
            for name in sorted(filenames):
                each()
                path = Path(dirpath) / name
                if not os.path.islink(path):
                    self.probe(path)

    def findings(self) -> list[Finding]:
        return [
            Finding(scanner="antivirus", rule_id="antivirus:file-blocked", severity="CRITICAL",
                    kind=KIND_BLOCKED_BY_ANTIVIRUS, message=BLOCKED_SENTENCE, file=rel or None)
            for rel in self.paths()
        ]
