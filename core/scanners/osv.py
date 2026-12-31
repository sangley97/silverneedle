"""Adapter for OSV-Scanner 2.8.1: known vulnerabilities and malicious packages in pinned dependencies.

The program never reads the repository. It reads a copy, in a new temporary folder, that holds only
npm and Python dependency files from an allow list. Reason: pointed at a repository it follows
"-r ../../file" in a requirements file out of the folder, and reads "flask>=1.0" as version 1.0.
In the copy a requirements file keeps only exact pins (name==version), each on its original line
number; every other line is blank. Links are not copied, and nothing outside the scanned folder
is opened. What is left out is listed as a gap.

The lookup is online (api.osv.dev). --no-call-analysis=all is required: call analysis can run the
repository's build scripts.

Exit codes: 0 and 1 are results, 128 is "no packages found", anything else is a failure. A file
that cannot be parsed is reported on stderr only, so stderr is read as well.
"""

from __future__ import annotations

import json
import os
import posixpath
import re
import shutil
import tempfile
import time
import tomllib
from collections.abc import Callable
from pathlib import Path
from typing import Any

from core.scanners.base import (
    KIND_MALICIOUS_PACKAGE,
    KIND_VULNERABLE_DEPENDENCY,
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

BIN_ENV = "SILVERNEEDLE_OSV_BIN"
DEFAULT_BIN = "osv-scanner"
NOT_RUN_VERSION = "không cần chạy"

MAX_FILES = 200  # dependency files found by name
MAX_INCLUDED = 50  # further files reached through -r and -c
MAX_FILE_BYTES = 20 * 1024 * 1024
MAX_LINE = 4000  # a longer requirements line is not a pin
MAX_UNSUPPORTED_LISTED = 20

NPM_LOCKS = ("package-lock.json", "npm-shrinkwrap.json", "yarn.lock", "pnpm-lock.yaml", "bun.lock")
PYTHON_LOCKS = ("poetry.lock", "uv.lock", "pdm.lock", "Pipfile.lock", "pylock.toml")
_UNSUPPORTED = frozenset({
    "pom.xml", "build.gradle", "build.gradle.kts", "gradle.lockfile", "buildscript-gradle.lockfile",
    "go.mod", "Cargo.toml", "Cargo.lock", "composer.json", "composer.lock", "Gemfile", "Gemfile.lock",
    "gems.locked", "packages.config", "packages.lock.json", "Directory.Packages.props", "pubspec.yaml",
    "pubspec.lock", "mix.exs", "mix.lock", "conan.lock", "conanfile.txt", "renv.lock", "Package.swift",
    "Package.resolved", "cabal.project.freeze", "stack.yaml.lock",
})
_UNSUPPORTED_SUFFIXES = (".csproj", ".vbproj", ".fsproj")
_MANIFESTS = ("package.json", "pyproject.toml", "setup.py", "setup.cfg", "Pipfile")

# Shown to the reader. No colon, so that the web page keeps the whole sentence.
NOT_FOUND_SENTENCE = (
    "Chưa tra được lỗ hổng thư viện vì không tìm thấy chương trình OSV-Scanner. Chạy lại start-windows.cmd "
    "để tải bản 2.8.1, hoặc đặt SILVERNEEDLE_OSV_BIN, rồi chạy lại lượt."
)
NETWORK_SENTENCE = (
    "Chưa tra được lỗ hổng thư viện vì không kết nối được tới api.osv.dev. Kiểm tra mạng rồi chạy lại lượt."
)
FAILED_SENTENCE = "OSV-Scanner chạy lỗi nên chưa tra được lỗ hổng thư viện. Kiểm tra OSV-Scanner 2.8.1 rồi chạy lại lượt."
TIMEOUT_SENTENCE = "OSV-Scanner chạy quá thời gian nên chưa tra được lỗ hổng thư viện."
STOPPED_SENTENCE = "Lượt bị dừng nên chưa tra được lỗ hổng thư viện."

_NETWORK_MARKS = ("api.osv.dev", "vulnmatch/osvdev", "request failed", "dial tcp")

_COMMENT = re.compile(r"(?<!\S)#.*")
_INCLUDE = re.compile(r"^(?:-[rc][ \t]*=?|--(?:requirement|constraint)(?:[ \t]*=|[ \t]))[ \t]*([^ \t]+)")
_OPTION_TAIL = re.compile(r"[ \t]-")
_PIN = re.compile(
    r"([A-Za-z0-9][A-Za-z0-9._-]*)[ \t]*(?:\[[^\]]*\])?[ \t]*(===?)[ \t]*([0-9A-Za-z][0-9A-Za-z.+!_-]*)"
)
_DRIVE = re.compile(r"^[A-Za-z]:")


class _Stop(Exception):
    """The scan ran out of time, or the user stopped it, while the copy was being made."""


class OsvScanner(Scanner):
    name = "osv-scanner"

    def __init__(self, binary: str | None = None) -> None:
        self.binary = binary or os.environ.get(BIN_ENV) or DEFAULT_BIN

    def version(self) -> str | None:
        out = run_command([self.binary, "--version"], timeout=60)
        match = re.search(r"osv-scanner version: (\d+\.\d+\.\d+)", out.stdout)
        return match.group(1) if match else None

    def run(self, target: Path, timeout: float, cancelled: Callable[[], bool] | None = None) -> ScanResult:
        started = time.monotonic()
        base = Path(tempfile.mkdtemp(prefix="sn-osv-")).resolve()
        try:
            return self._run(target.resolve(), base, started, timeout, cancelled)
        except _Stop as stop:
            if str(stop) == "timeout":
                return self._failure(STATUS_TIMEOUT, f"timed out after {timeout:g} s", TIMEOUT_SENTENCE, started)
            return self._failure(STATUS_ERROR, "stopped by the user", STOPPED_SENTENCE, started)
        except OSError as exc:
            return self._failure(STATUS_ERROR, type(exc).__name__, FAILED_SENTENCE, started)
        finally:
            shutil.rmtree(base, ignore_errors=True)

    def _run(self, root: Path, base: Path, started: float, timeout: float, cancelled) -> ScanResult:
        def check() -> None:
            if cancelled is not None and cancelled():
                raise _Stop("cancelled")
            if time.monotonic() - started >= timeout:
                raise _Stop("timeout")

        copy = _Copy(root, base / "tree", check)
        copy.build()
        if not copy.staged:  # nothing to look up: the program is not needed, so it may be missing
            return ScanResult(
                scanner=self.name,
                status=STATUS_OK,
                version=NOT_RUN_VERSION,
                duration_seconds=time.monotonic() - started,
                coverage=Coverage(gaps=copy.gaps(), complete=not copy.incomplete),
            )
        config = base / "config.toml"
        config.write_text("", encoding="utf-8")
        args = [
            self.binary, "scan", "source",
            "--no-call-analysis=all", "--no-resolve", "--no-ignore", "--recursive",
            "--format", "json",
            "--config", str(config),
            str(copy.tree),
        ]
        check()
        out = run_command(args, timeout=max(timeout - (time.monotonic() - started), 0.1), cwd=base,
                          cancelled=cancelled)
        if out.cancelled:
            raise _Stop("cancelled")
        if out.timed_out:
            raise _Stop("timeout")
        if out.not_found:
            return self._failure(STATUS_ERROR, NOT_FOUND_SENTENCE, NOT_FOUND_SENTENCE, started, args)
        version = self.version()
        if out.returncode not in (0, 1, 128):
            offline = out.returncode == 127 and any(mark in out.stderr for mark in _NETWORK_MARKS)
            sentence = NETWORK_SENTENCE if offline else FAILED_SENTENCE
            return self._failure(STATUS_ERROR, sentence, sentence, started, args, version, out.returncode)
        findings: list[Finding] = []
        if out.returncode != 128:
            try:
                findings = copy.findings(json.loads(out.stdout))
            except (ValueError, KeyError, TypeError, AttributeError):
                return self._failure(STATUS_ERROR, "stdout is not a JSON report", FAILED_SENTENCE, started, args,
                                     version, out.returncode)
        copy.read_errors(out.stderr)
        return ScanResult(
            scanner=self.name,
            status=STATUS_OK,
            version=version,
            exit_code=out.returncode,
            duration_seconds=time.monotonic() - started,
            command=args,
            findings=findings,
            coverage=Coverage(scanned=sorted(copy.staged.values()), gaps=copy.gaps(), complete=not copy.incomplete),
        )

    def _failure(self, status, error, reason, started, args=None, version=None, exit_code=None) -> ScanResult:
        return ScanResult(
            scanner=self.name,
            status=status,
            version=version,
            exit_code=exit_code,
            duration_seconds=time.monotonic() - started,
            command=args or [],
            coverage=Coverage(gaps=[Gap("thư viện", reason)]),
            error=error,
        )


class _Copy:
    """Builds the folder the program reads, and maps what it reports back to the repository."""

    def __init__(self, root: Path, tree: Path, check: Callable[[], None]) -> None:
        self.root = root
        self.tree = tree
        self.check = check
        self.staged: dict[str, str] = {}  # path in the copy -> path in the repository
        self.pins: dict[str, dict[tuple[str, str], int]] = {}  # repository path -> (name, version) -> line
        self.incomplete = False
        self._bun_binary: set[str] = set()  # folders that hold a bun.lockb
        self._gaps: list[Gap] = []

    def gap(self, item: str, reason: str, blocking: bool = False) -> None:
        self._gaps.append(Gap(item, reason))
        self.incomplete = self.incomplete or blocking

    def gaps(self) -> list[Gap]:
        return list(dict.fromkeys(self._gaps))

    # --- building ---------------------------------------------------------------------------

    def build(self) -> None:
        self.tree.mkdir(parents=True)
        locks, requirements, other_requirements, manifests, unsupported = self._walk()
        found = sorted(locks + requirements)
        for rel in found[MAX_FILES:]:
            self.gap(rel, f"quá giới hạn {MAX_FILES} file khai báo nên chưa tra", True)
        chosen = found[:MAX_FILES]
        for rel in chosen:
            if rel in locks and self._small(rel):
                self._put(rel, rel, (self.root / rel).read_bytes())
        read = self._requirements([rel for rel in chosen if rel in requirements], set(requirements))
        for rel in other_requirements:
            if rel not in read:
                self.gap(rel, "tên file không khớp requirements*.txt nên chưa tra")
        self._declared_only(manifests, locks, requirements)
        for rel in unsupported[:MAX_UNSUPPORTED_LISTED]:
            self.gap(rel, "chưa hỗ trợ hệ thư viện này")
        if len(unsupported) > MAX_UNSUPPORTED_LISTED:
            self.gap("thư viện", f"còn {len(unsupported) - MAX_UNSUPPORTED_LISTED} file thuộc hệ thư viện chưa hỗ trợ")

    def _walk(self) -> tuple[list[str], list[str], list[str], list[str], list[str]]:
        locks: list[str] = []
        requirements: list[str] = []
        other_requirements: list[str] = []
        manifests: list[str] = []
        unsupported: list[str] = []
        for dirpath, dirnames, filenames in os.walk(self.root, followlinks=False):
            self.check()
            folder = Path(dirpath)
            kept = []
            for name in sorted(dirnames):
                if _is_link(folder / name):
                    self.gap((folder / name).relative_to(self.root).as_posix(), "là liên kết nên không đọc")
                elif name not in (".git", "node_modules"):
                    kept.append(name)
            dirnames[:] = kept
            for name in sorted(filenames):
                path = folder / name
                rel = path.relative_to(self.root).as_posix()
                is_text = name.endswith(".txt") and "requirements" in name
                if name in NPM_LOCKS or name in PYTHON_LOCKS:
                    group = locks
                elif is_text:
                    group = requirements if name.startswith("requirements") else other_requirements
                elif name in _MANIFESTS:
                    group = manifests
                elif name in _UNSUPPORTED or name.endswith(_UNSUPPORTED_SUFFIXES):
                    group = unsupported
                elif name == "bun.lockb":
                    self.gap(rel, "chưa hỗ trợ file khoá dạng nhị phân")
                    self._bun_binary.add(posixpath.dirname(rel))
                    continue
                else:
                    continue
                if _is_link(path):
                    self.gap(rel, "là liên kết nên không đọc")
                elif path.is_file():
                    if path.resolve().is_relative_to(self.root):
                        group.append(rel)
                    else:
                        self.gap(rel, "nằm ngoài thư mục quét nên không đọc")
        return locks, requirements, other_requirements, manifests, unsupported

    def _small(self, rel: str) -> bool:
        if (self.root / rel).stat().st_size <= MAX_FILE_BYTES:
            return True
        self.gap(rel, f"file lớn hơn {MAX_FILE_BYTES} byte nên chưa tra", True)
        return False

    def _put(self, staged: str, rel: str, content: bytes) -> None:
        path = self.tree / staged
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        self.staged[staged] = rel

    def _requirements(self, direct: list[str], by_name: set[str]) -> set[str]:
        """Filter each requirements file and the files it includes, once each. Returns the files read."""
        queue = list(direct)
        seen = set(by_name)
        included = 0
        read: set[str] = set()
        while queue:
            self.check()
            rel = queue.pop(0)
            if not self._small(rel):
                continue
            read.add(rel)
            text, pins, includes, dropped = filter_requirements(_decode((self.root / rel).read_bytes()))
            if pins:
                staged = rel if rel in by_name else f"{rel.removesuffix('.txt')}.sn-requirements.txt"
                self._put(staged, rel, text.encode("utf-8"))
                self.pins[rel] = pins
            for reason, lines in (
                ("không ghim phiên bản nên chưa tra", dropped["unpinned"]),
                ("là tuỳ chọn pip hoặc đường dẫn URL nên chưa tra", dropped["option"]),
            ):
                if lines:
                    self.gap(rel, f"dòng {_ranges(lines)} {reason}")
            for line, target in includes:
                name = self._include(rel, line, target)
                if name is None or name in seen:
                    continue
                seen.add(name)
                if included >= MAX_INCLUDED:
                    self.gap(name, f"quá giới hạn {MAX_INCLUDED} file đi theo -r và -c nên chưa tra", True)
                    continue
                included += 1
                queue.append(name)
        return read

    def _include(self, source: str, line: int, target: str) -> str | None:
        """The repository path an -r or -c line names, or None with a gap. Nothing outside is touched:
        the text of the path is judged first, so a network or absolute path is never opened."""
        value = target.strip("\"'").replace("\\", "/")
        outside = "://" in value or value.startswith(("/", "~")) or bool(_DRIVE.match(value))
        rel = "" if outside else posixpath.normpath(posixpath.join(posixpath.dirname(source), value))
        if outside or rel == ".." or rel.startswith("../"):
            self.gap(source, f"dòng {line} trỏ tới file ngoài thư mục quét nên không đọc")
            return None
        current = self.root
        for part in rel.split("/"):
            current = current / part
            if _is_link(current):
                self.gap(source, f"dòng {line} trỏ tới một liên kết nên không đọc")
                return None
        if not current.is_file() or not current.resolve().is_relative_to(self.root):
            self.gap(source, f"dòng {line} trỏ tới file không có trong thư mục quét")
            return None
        return rel

    def _declared_only(self, manifests: list[str], locks: list[str], requirements: list[str]) -> None:
        """A manifest that names libraries, with no lockfile in its folder or above, is not looked up."""
        npm = {posixpath.dirname(r) for r in locks if posixpath.basename(r) in NPM_LOCKS}
        npm |= self._bun_binary
        python = {posixpath.dirname(r) for r in locks if posixpath.basename(r) in PYTHON_LOCKS}
        python |= {posixpath.dirname(r) for r in requirements}
        for rel in manifests:
            covered = npm if posixpath.basename(rel) == "package.json" else python
            folder = posixpath.dirname(rel)
            while folder and folder not in covered:
                folder = posixpath.dirname(folder)
            if folder in covered or (self.root / rel).stat().st_size > MAX_FILE_BYTES:
                continue
            if _declares(posixpath.basename(rel), _decode((self.root / rel).read_bytes())):
                self.gap(rel, "khai báo thư viện nhưng không có file khoá")

    # --- reading what the program reported -------------------------------------------------

    def findings(self, report: dict[str, Any]) -> list[Finding]:
        by_stage = {os.path.normcase(os.path.realpath(self.tree / staged)): rel for staged, rel in self.staged.items()}
        packages: dict[tuple[str, str, str], list[dict[str, Any]]] = {}
        for result in report.get("results") or []:
            rel = by_stage[os.path.normcase(os.path.realpath(result["source"]["path"]))]
            for entry in result.get("packages") or []:
                package = entry["package"]
                key = (rel, _clean(package.get("name")), _clean(package.get("version") or package.get("commit")))
                packages.setdefault(key, []).append(entry)
        lines: dict[str, list[str]] = {}
        found: list[Finding] = []
        for (rel, name, version), entries in sorted(packages.items()):
            self.check()
            if rel in self.pins:
                line = self.pins[rel].get((_python_name(name), version))
            else:
                if rel not in lines:
                    lines[rel] = _decode((self.root / rel).read_bytes()).split("\n")
                line = _line_of(lines[rel], name, version, posixpath.basename(rel) in PYTHON_LOCKS)
            found.extend(_package_findings(rel, line, name, version, entries))
        return found

    def read_errors(self, stderr: str) -> None:
        marker = f"{self.tree.parent.name}/{self.tree.name}/"
        for text in stderr.replace("\\", "/").splitlines():
            if not (text.startswith("Error") or "could not extract" in text):
                continue
            rel = next((orig for staged, orig in self.staged.items() if f"{marker}{staged}:" in text), None)
            if rel is None:
                self.gap("thư viện", "OSV-Scanner báo lỗi khi đọc một file", True)
            else:
                self.gap(rel, "OSV-Scanner không đọc được file này (file hỏng hoặc sai định dạng)", True)


def filter_requirements(text: str) -> tuple[str, dict[tuple[str, str], int], list[tuple[int, str]], dict[str, list[int]]]:
    """Keep only exact pins, each on its own original line number.

    Returns (the filtered text, (name, version) -> line, the -r and -c lines, the dropped lines).
    A marker after ";" is an install condition: it is cut off and never read as a version.
    """
    physical = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    out = [""] * len(physical)
    pins: dict[tuple[str, str], int] = {}
    includes: list[tuple[int, str]] = []
    dropped: dict[str, list[int]] = {"unpinned": [], "option": []}
    parts: list[str] = []
    start = 0
    for number, raw in enumerate(physical, 1):
        if not parts:
            start = number
        if raw.endswith("\\") and not raw.lstrip().startswith("#") and number < len(physical):
            parts.append(raw[:-1])
            continue
        parts.append(raw)
        line = "".join(parts).strip()
        parts = []
        if line.startswith("#"):
            continue
        line = _COMMENT.sub("", line).strip()
        if not line:
            continue
        if len(line) > MAX_LINE:
            dropped["unpinned"].append(start)
            continue
        include = _INCLUDE.match(line)
        if include:
            includes.append((start, include.group(1)))
            continue
        if line.startswith(("-", ".", "/")) or "://" in line:
            dropped["option"].append(start)
            continue
        requirement = line.split(";", 1)[0]
        tail = _OPTION_TAIL.search(requirement)
        if tail:
            requirement = requirement[: tail.start()]
        pin = _PIN.fullmatch(requirement.strip())
        if pin is None or not any(c.isdigit() for c in pin.group(3)):
            dropped["unpinned"].append(start)
            continue
        name, operator, version = pin.groups()
        out[start - 1] = f"{name}{operator}{version}"
        pins.setdefault((_python_name(name), version), start)
    return "\n".join(out), pins, includes, dropped


def _is_link(path: Path) -> bool:
    return path.is_symlink() or os.path.isjunction(path)


def _decode(raw: bytes) -> str:
    encoding = "utf-16" if raw.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig"
    return raw.decode(encoding, errors="replace")


def _declares(name: str, text: str) -> bool:
    """True when a manifest names at least one library."""
    try:
        if name == "package.json":
            data = json.loads(text)
            keys = ("dependencies", "devDependencies", "optionalDependencies", "peerDependencies")
            return any(data.get(key) for key in keys)
        if name == "pyproject.toml":
            data = tomllib.loads(text)
            poetry = data.get("tool", {}).get("poetry", {}).get("dependencies", {})
            return bool(data.get("project", {}).get("dependencies")) or any(key != "python" for key in poetry)
        if name == "Pipfile":
            data = tomllib.loads(text)
            return bool(data.get("packages") or data.get("dev-packages"))
    except (ValueError, AttributeError, TypeError, RecursionError):
        return False
    return "install_requires" in text


def _python_name(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _clean(value: Any) -> str:
    """A package name or version from the repository, safe to put in one line of text."""
    return "".join(c for c in str(value or "?") if c.isprintable() and not c.isspace())[:80]


def _line_of(lines: list[str], name: str, version: str, python: bool) -> int | None:
    """The line that names this package, near a line that has this version. None when not found."""
    word = r"[-_.]+".join(map(re.escape, re.split(r"[-_.]+", name))) if python else re.escape(name)
    name_pattern = re.compile(rf"(?<![A-Za-z0-9_.-]){word}(?![A-Za-z0-9_.-])", re.IGNORECASE if python else 0)
    version_pattern = re.compile(rf"(?<![0-9A-Za-z.]){re.escape(version)}(?![0-9A-Za-z.+-])")
    for index, text in enumerate(lines):
        if version not in text or not version_pattern.search(text):
            continue
        for back in range(index, max(index - 6, -1), -1):
            if name_pattern.search(lines[back]):
                return back + 1
    return None


def _package_findings(rel: str, line: int | None, name: str, version: str, entries: list[dict]) -> list[Finding]:
    """At most one finding for a malicious advisory and one for the other vulnerabilities."""
    groups: list[tuple[list[str], str]] = []
    for entry in entries:
        rows = entry.get("groups") or [{"ids": [v.get("id")]} for v in entry.get("vulnerabilities") or []]
        for row in rows:
            ids = [str(i) for i in (row.get("ids") or []) + (row.get("aliases") or [])]
            groups.append((ids, str(row.get("max_severity") or "")))
    malicious = sorted({i for ids, _ in groups for i in ids if i.startswith("MAL-")})
    others = {
        tuple(sorted(set(ids))): score for ids, score in groups if not any(i.startswith("MAL-") for i in ids)
    }
    found: list[Finding] = []

    def add(kind: str, severity: str, detail: str, message: str) -> None:
        found.append(Finding(scanner="osv-scanner", rule_id=f"{name}@{version}, {detail}", severity=severity,
                             kind=kind, message=message, file=rel, line=line))

    if malicious:
        listed = _clean_ids(malicious)
        add(KIND_MALICIOUS_PACKAGE, "CRITICAL", listed, f"{name} {version} is reported as malicious ({listed})")
    if others:
        severity = max((_severity(score) for score in others.values()), key=_ORDER.index)
        add(KIND_VULNERABLE_DEPENDENCY, severity, f"{len(others)} lỗ hổng",
            f"{name} {version} has {len(others)} known vulnerabilities ({_clean_ids([ids[0] for ids in others])})")
    return found


_ORDER = ("LOW", "MEDIUM", "HIGH", "CRITICAL")


def _severity(score: str) -> str:
    """CVSS score to severity. No score counts as MEDIUM."""
    try:
        value = float(score)
    except ValueError:
        return "MEDIUM"
    if value >= 9:
        return "CRITICAL"
    if value >= 7:
        return "HIGH"
    return "MEDIUM" if value >= 4 else "LOW"


def _clean_ids(ids: list[str]) -> str:
    text = " ".join(_clean(i) for i in ids[:3])
    return text if len(ids) <= 3 else f"{text} +{len(ids) - 3}"


def _ranges(numbers: list[int]) -> str:
    """1, 3-5: consecutive line numbers are joined."""
    spans: list[list[int]] = []
    for number in sorted(set(numbers)):
        if spans and number == spans[-1][1] + 1:
            spans[-1][1] = number
        else:
            spans.append([number, number])
    return ", ".join(str(a) if a == b else f"{a}-{b}" for a, b in spans)
