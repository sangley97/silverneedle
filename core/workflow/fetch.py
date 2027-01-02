"""Download one public GitHub repository into an empty directory, and parse the link that names it.

parse_github_url is the one rule for links: the API uses it to answer 422 at once, and the
download uses the same result. Accepted forms:
  https://github.com/<owner>/<repo>[.git]
  https://github.com/<owner>/<repo>/tree/<ref>/<dir>      (ref: one path segment; dir: no "..", no absolute path)

The download only copies files. Nothing from the repository is run: git clone does not
run hooks, and the checkout is not built, installed or executed afterwards.

git runs with its own clean environment, not the user's: no global or system config, no
credential helper, no askpass, no prompt, no Git LFS download, no template or hooks path.
Only https is allowed for the transport. A checkout that still holds Git LFS pointers is
reported as not scanned by the caller (SourceInfo.lfs_pointers).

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
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from core.scanners.blocked import BlockedFiles

CLONE_TIMEOUT = 120.0
MAX_FILES = 5000
MAX_BYTES = 100 * 1024 * 1024
LFS_POINTER_PREFIX = b"version https://git-lfs.github.com/spec/v1"
LFS_POINTER_MAX_BYTES = 1024
SEGMENT = r"[A-Za-z0-9_.-]+"
_REPO_RE = re.compile(rf"^https://github\.com/({SEGMENT})/({SEGMENT})/?$")
_TREE_RE = re.compile(rf"^https://github\.com/({SEGMENT})/({SEGMENT})/tree/({SEGMENT})(?:/(.+?))?/?$")
_SEGMENT_RE = re.compile(rf"^{SEGMENT}$")
_COMMIT = re.compile(r"^[0-9a-f]{40}$")

# Options given on every git command line. Empty values turn the feature off.
GIT_OPTIONS = (
    "-c", "credential.helper=",
    "-c", "core.symlinks=false",
    "-c", "init.templateDir=",
    "-c", "core.hooksPath=",
)


class FetchError(Exception):
    """The repository could not be downloaded or is outside the limits. The message is safe to show."""


@dataclass(frozen=True)
class RepoLink:
    owner: str
    repo: str
    ref: str | None  # None means the default branch
    subdir: str | None  # None means the whole repository

    def clone_url(self) -> str:
        return f"https://github.com/{self.owner}/{self.repo}.git"


def _name(owner: str, repo: str) -> tuple[str, str]:
    """Owner and repo as GitHub names them. A trailing .git is part of the link syntax, not the name,
    and "." or ".." are never names (they would point outside the GitHub namespace)."""
    if repo.endswith(".git"):
        repo = repo[: -len(".git")]
    if owner in (".", "..") or repo in ("", ".", ".."):
        raise ValueError("tên chủ hoặc repo không hợp lệ")
    return owner, repo


def parse_github_url(source_url: str) -> RepoLink:
    """The single rule for links. Raises ValueError with a Vietnamese message for anything else."""
    url = source_url.strip()
    match = _REPO_RE.match(url)
    if match:
        owner, repo = _name(match.group(1), match.group(2))
        return RepoLink(owner, repo, None, None)
    match = _TREE_RE.match(url)
    if match is None:
        raise ValueError("chỉ nhận link https://github.com/<chủ>/<repo> hoặc .../tree/<nhánh>/<thư mục>")
    owner, repo = _name(match.group(1), match.group(2))
    ref, subdir = match.group(3), match.group(4)
    if ref.startswith("-"):
        raise ValueError("tên nhánh không hợp lệ")
    if subdir is None:
        return RepoLink(owner, repo, ref, None)
    parts = subdir.split("/")
    for part in parts:
        if part in ("", ".", "..") or _SEGMENT_RE.match(part) is None:
            raise ValueError("thư mục trong link không hợp lệ: chỉ dùng tên thư mục thường, không có '..'")
    return RepoLink(owner, repo, ref, "/".join(parts))


@dataclass(frozen=True)
class SourceInfo:
    commit: str
    files: int
    total_bytes: int
    lfs_pointers: tuple[str, ...] = field(default_factory=tuple)
    subdir: str | None = None  # the folder the link named, relative to the repository root
    blocked: tuple[str, ...] = ()  # files the antivirus refused while measuring, relative to the repository root


def git_env(config_home: Path, allow_protocols: str = "https") -> dict[str, str]:
    """A fresh environment for git. Nothing from the user's shell is passed on, so no token or
    credential variable can reach git. config_home is an empty directory that the caller owns."""
    empty_config = config_home / "empty.gitconfig"
    empty_config.write_text("", encoding="utf-8")
    env = {
        "PATH": os.environ.get("PATH", ""),
        "SYSTEMROOT": os.environ.get("SYSTEMROOT", ""),
        "HOME": str(config_home),
        "USERPROFILE": str(config_home),
        "GIT_CONFIG_GLOBAL": str(empty_config),
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_ASKPASS": "",
        "SSH_ASKPASS": "",
        "GCM_INTERACTIVE": "never",
        "GIT_LFS_SKIP_SMUDGE": "1",
        "GIT_ALLOW_PROTOCOL": allow_protocols,
    }
    return env


def fetch_source(
    source_url: str,
    dest: Path,
    timeout: float = CLONE_TIMEOUT,
    *,
    allow_protocols: str = "https",
    clone_url: str | None = None,
) -> SourceInfo:
    """Clone the link's branch (depth 1) into dest, drop .git, and measure the checkout.

    allow_protocols and clone_url are only changed by tests, which clone a local repository;
    the app always uses https and the GitHub address derived from the link.
    """
    link = parse_github_url(source_url)
    url = clone_url or link.clone_url()
    dest.mkdir(parents=True, exist_ok=True)
    config_home = Path(tempfile.mkdtemp(prefix="sn-git-"))
    try:
        env = git_env(config_home, allow_protocols)
        return _clone_and_measure(url, link, dest, timeout, env)
    finally:
        shutil.rmtree(config_home, ignore_errors=True)


def _clone_and_measure(url: str, link: RepoLink, dest: Path, timeout: float, env: dict[str, str]) -> SourceInfo:
    if link.ref and _COMMIT.match(link.ref):
        _fetch_commit(url, link.ref, dest, timeout, env)
    else:
        _clone_branch(url, link, dest, timeout, env)

    head = subprocess.run(
        ["git", *GIT_OPTIONS, "-C", str(dest), "rev-parse", "HEAD"],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30, check=False, env=env,
        stdin=subprocess.DEVNULL,
    )
    commit = head.stdout.strip()
    if head.returncode != 0 or not _COMMIT.match(commit):
        raise FetchError("không đọc được commit của repo")

    git_dir = dest / ".git"
    if git_dir.exists():
        shutil.rmtree(git_dir, onerror=_make_writable)
    if link.subdir is not None:
        _check_subdir(dest, link.subdir)
    blocked = BlockedFiles(dest)
    files, total, pointers = _measure(dest, blocked)
    return SourceInfo(commit=commit, files=files, total_bytes=total,
                      lfs_pointers=tuple(pointers), subdir=link.subdir,
                      blocked=tuple(blocked.paths()))


def _git(args: list[str], dest: Path, timeout: float, env: dict[str, str]) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(
            ["git", *GIT_OPTIONS, "-C", str(dest), *args],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=timeout, check=False, env=env, stdin=subprocess.DEVNULL,
        )
    except subprocess.TimeoutExpired as exc:
        raise FetchError(f"tải repo quá {timeout:g} giây") from exc
    except FileNotFoundError as exc:
        raise FetchError("không tìm thấy git trên máy") from exc


def _clone_branch(url: str, link: RepoLink, dest: Path, timeout: float, env: dict[str, str]) -> None:
    """Default branch, or a branch/tag name: one shallow clone."""
    branch = ["--branch", link.ref] if link.ref else []
    try:
        proc = subprocess.run(
            ["git", *GIT_OPTIONS, "clone", "--depth", "1", "--single-branch", "--no-tags", "--quiet",
             *branch, url, str(dest)],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=timeout, check=False, env=env, stdin=subprocess.DEVNULL,
        )
    except subprocess.TimeoutExpired as exc:
        raise FetchError(f"tải repo quá {timeout:g} giây") from exc
    except FileNotFoundError as exc:
        raise FetchError("không tìm thấy git trên máy") from exc
    if proc.returncode != 0:
        raise FetchError(_clone_error(proc.stderr))


def _fetch_commit(url: str, sha: str, dest: Path, timeout: float, env: dict[str, str]) -> None:
    """A commit given in the link: git clone --branch does not take a SHA, so fetch that one commit
    at depth 1 into an empty repository and check it out."""
    try:
        proc = subprocess.run(
            ["git", *GIT_OPTIONS, "init", "--quiet", str(dest)],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout, check=False, env=env,
            stdin=subprocess.DEVNULL,
        )
    except subprocess.TimeoutExpired as exc:
        raise FetchError(f"tải repo quá {timeout:g} giây") from exc
    except FileNotFoundError as exc:
        raise FetchError("không tìm thấy git trên máy") from exc
    if proc.returncode != 0:
        raise FetchError("git không tạo được thư mục tải")
    fetched = _git(["fetch", "--depth", "1", "--quiet", "--no-tags", url, sha], dest, timeout, env)
    if fetched.returncode != 0:
        raise FetchError(_clone_error(fetched.stderr))
    checked = _git(["checkout", "--quiet", "FETCH_HEAD"], dest, timeout, env)
    if checked.returncode != 0:
        raise FetchError("không đọc được commit trong link")


def _check_subdir(root: Path, subdir: str) -> None:
    """The folder must exist inside the checkout, and no part of its path may be a symlink.
    Together with the segment check in parse_github_url, nothing can point outside the checkout."""
    current = root
    for part in subdir.split("/"):
        current = current / part
        if current.is_symlink():
            raise FetchError("thư mục trong link là đường dẫn liên kết, không được quét")
    if not current.is_dir():
        raise FetchError("thư mục trong link không có trong repo")
    if not current.resolve().is_relative_to(root.resolve()):
        raise FetchError("thư mục trong link nằm ngoài repo")


def _clone_error(stderr: str) -> str:
    text = stderr.lower()
    # A private repo asks for a login; with prompts off git says so instead. Same message as not found,
    # because from outside the two cannot be told apart.
    if ("not found" in text or "does not exist" in text or "could not read from remote" in text
            or "terminal prompts disabled" in text or "could not read username" in text
            or "authentication failed" in text):
        return "không tìm thấy repo, hoặc repo không công khai, hoặc nhánh không tồn tại"
    if "could not resolve host" in text or "unable to access" in text:
        return "không kết nối được tới GitHub"
    return "git không tải được repo"


def _measure(root: Path, blocked: BlockedFiles | None = None) -> tuple[int, int, list[str]]:
    """Count files and bytes without following symlinks; stop as soon as a limit is passed.
    A file the antivirus refuses is recorded in blocked.
    Also list the small files that are still Git LFS pointers (their real content was not downloaded)."""
    files = 0
    total = 0
    pointers: list[str] = []
    blocked = blocked if blocked is not None else BlockedFiles(root)
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames.sort()
        for name in filenames:
            path = Path(dirpath) / name
            files += 1
            if files > MAX_FILES:
                raise FetchError(f"repo có hơn {MAX_FILES} file, vượt trần của bản này")
            try:
                st = path.lstat()
            except OSError as exc:
                blocked.check(exc, path)
                continue
            if stat.S_ISREG(st.st_mode):
                total += st.st_size
                if total > MAX_BYTES:
                    raise FetchError(f"repo lớn hơn {MAX_BYTES // (1024 * 1024)} MB, vượt trần của bản này")
                if st.st_size <= LFS_POINTER_MAX_BYTES and _is_lfs_pointer(path, blocked):
                    pointers.append(path.relative_to(root).as_posix())
    return files, total, pointers


def _is_lfs_pointer(path: Path, blocked: BlockedFiles) -> bool:
    if blocked.probe(path):  # first read of the file: ask Windows, so the antivirus code is not lost
        return False
    try:
        with path.open("rb") as fh:
            return fh.read(len(LFS_POINTER_PREFIX)) == LFS_POINTER_PREFIX
    except OSError as exc:
        blocked.check(exc, path)
        return False


def _make_writable(func, path, _exc_info) -> None:
    # Git marks pack files read-only; Windows will not delete them otherwise.
    os.chmod(path, stat.S_IWRITE)
    func(path)


def remove_tree(path: Path) -> None:
    """Delete a downloaded checkout, including read-only git pack files. Errors are ignored:
    a leftover folder is reported by the caller's own checks, never by a crash."""
    if path.exists():
        shutil.rmtree(path, onerror=_make_writable, ignore_errors=True)
