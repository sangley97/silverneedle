"""Download one public GitHub repository at its default branch into an empty directory.

The download only copies files. Nothing from the repository is run: git clone does not
run hooks, and the checkout is not built, installed or executed afterwards.

Limits: the clone must finish within CLONE_TIMEOUT seconds, and the checkout must stay
within MAX_FILES files and MAX_BYTES bytes. Past a limit the download is refused with a
FetchError that says which limit was hit.
"""

from __future__ import annotations

import os
import re
import shutil
import stat
import subprocess
from dataclasses import dataclass
from pathlib import Path

CLONE_TIMEOUT = 120.0
MAX_FILES = 5000
MAX_BYTES = 100 * 1024 * 1024

_GITHUB_REPO = re.compile(r"^https://github\.com/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+?)(?:\.git)?/?$")
_COMMIT = re.compile(r"^[0-9a-f]{40}$")


class FetchError(Exception):
    """The repository could not be downloaded or is outside the limits. The message is safe to show."""


@dataclass(frozen=True)
class SourceInfo:
    commit: str
    files: int
    total_bytes: int


def clone_url(source_url: str) -> str:
    match = _GITHUB_REPO.match(source_url)
    if match is None:
        raise FetchError("link không phải repo GitHub công khai")
    owner, repo = match.group(1), match.group(2)
    return f"https://github.com/{owner}/{repo}.git"


def fetch_source(source_url: str, dest: Path, timeout: float = CLONE_TIMEOUT) -> SourceInfo:
    """Clone the default branch (depth 1) into dest, drop .git, and measure the checkout."""
    url = clone_url(source_url)
    dest.mkdir(parents=True, exist_ok=True)
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never"}
    try:
        proc = subprocess.run(
            ["git", "clone", "--depth", "1", "--single-branch", "--no-tags", "--quiet", url, str(dest)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
            env=env,
        )
    except subprocess.TimeoutExpired as exc:
        raise FetchError(f"tải repo quá {timeout:g} giây") from exc
    except FileNotFoundError as exc:
        raise FetchError("không tìm thấy git trên máy") from exc
    if proc.returncode != 0:
        raise FetchError(_clone_error(proc.stderr))

    head = subprocess.run(
        ["git", "-C", str(dest), "rev-parse", "HEAD"],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30, check=False, env=env,
    )
    commit = head.stdout.strip()
    if head.returncode != 0 or not _COMMIT.match(commit):
        raise FetchError("không đọc được commit của repo")

    shutil.rmtree(dest / ".git", onerror=_make_writable)
    files, total = _measure(dest)
    return SourceInfo(commit=commit, files=files, total_bytes=total)


def _clone_error(stderr: str) -> str:
    text = stderr.lower()
    if "not found" in text or "does not exist" in text or "could not read from remote" in text:
        return "không tìm thấy repo, hoặc repo không công khai"
    if "could not resolve host" in text or "unable to access" in text:
        return "không kết nối được tới GitHub"
    return "git không tải được repo"


def _measure(root: Path) -> tuple[int, int]:
    """Count files and bytes without following symlinks; stop as soon as a limit is passed."""
    files = 0
    total = 0
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames.sort()
        for name in filenames:
            path = Path(dirpath) / name
            files += 1
            if files > MAX_FILES:
                raise FetchError(f"repo có hơn {MAX_FILES} file, vượt trần của bản này")
            try:
                st = path.lstat()
            except OSError:
                continue
            if stat.S_ISREG(st.st_mode):
                total += st.st_size
                if total > MAX_BYTES:
                    raise FetchError(f"repo lớn hơn {MAX_BYTES // (1024 * 1024)} MB, vượt trần của bản này")
    return files, total


def _make_writable(func, path, _exc_info) -> None:
    # Git marks pack files read-only; Windows will not delete them otherwise.
    os.chmod(path, stat.S_IWRITE)
    func(path)
