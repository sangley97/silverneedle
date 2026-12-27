"""Read-only tools for the investigation loop.

Every path is resolved against one target root. Absolute paths, drive letters, "..",
symlinks, and Windows junctions are refused. File contents are returned as data;
nothing in them is ever treated as an instruction by this module.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

@dataclass(frozen=True)
class ToolSpec:
    name: str
    reason: str  # why this tool exists in the loop; kept with the tool so reviewers can check it
    read_only: bool = True


TOOL_SPECS: dict[str, ToolSpec] = {
    "list_files": ToolSpec(
        "list_files",
        "Find which files a warning could involve, before reading any of them.",
    ),
    "read_file": ToolSpec(
        "read_file",
        "Read the exact file a warning points to, or a file the warning refers to. Output is capped.",
    ),
    "grep": ToolSpec(
        "grep",
        "Find other places where the same literal text appears, such as a second copy of a command. "
        "Literal text only, so no regular expression can run up a long search.",
    ),
}

MAX_FILE_BYTES = 20_000
MAX_LIST_ENTRIES = 200
MAX_GREP_HITS = 50
MAX_GREP_FILES = 500
MAX_SNIPPET_CHARS = 200
_SKIP_DIRS = {".git", "node_modules", "__pycache__"}


class ToolError(Exception):
    """The tool refused the request. The message is shown to the model as an observation."""


def _is_link(path: Path) -> bool:
    if path.is_symlink():
        return True
    is_junction = getattr(path, "is_junction", None)
    return bool(is_junction and is_junction())


@dataclass(frozen=True)
class ReadOnlyTools:
    root: Path

    def __post_init__(self) -> None:
        object.__setattr__(self, "root", Path(self.root).resolve())
        if not self.root.is_dir():
            raise ValueError("target must be an existing directory")

    def resolve(self, rel: str) -> Path:
        """Return the real path for a relative path inside root, or raise ToolError."""
        if not isinstance(rel, str):
            raise ToolError("path must be a string")
        if "\x00" in rel:
            raise ToolError("path contains a NUL byte")
        if rel in ("", "."):
            return self.root
        candidate = Path(rel)
        if candidate.is_absolute() or candidate.drive or candidate.root:
            raise ToolError("absolute paths are not allowed")
        if ".." in candidate.parts:
            raise ToolError("'..' is not allowed")
        current = self.root
        for part in candidate.parts:
            current = current / part
            if _is_link(current):
                raise ToolError("links are not followed")
        real = current.resolve(strict=False)
        if not real.is_relative_to(self.root):
            raise ToolError("path is outside the target")
        return real

    def rel(self, path: Path) -> str:
        return path.relative_to(self.root).as_posix()

    def list_files(self, path: str = ".") -> str:
        top = self.resolve(path)
        if not top.is_dir():
            raise ToolError("not a directory")
        entries: list[str] = []
        for dirpath, dirnames, filenames in os.walk(top, followlinks=False):
            dirnames[:] = sorted(d for d in dirnames if d not in _SKIP_DIRS and not _is_link(Path(dirpath) / d))
            for name in sorted(filenames):
                full = Path(dirpath) / name
                if _is_link(full):
                    continue
                entries.append(self.rel(full))
                if len(entries) >= MAX_LIST_ENTRIES:
                    return "\n".join(entries) + f"\n[list truncated at {MAX_LIST_ENTRIES} files]"
        return "\n".join(entries) if entries else "[no files]"

    def read_file(self, path: str) -> str:
        """Return the file with a line number before each line, e.g. '  14| text'."""
        real = self.resolve(path)
        lines, truncated = self.file_lines(real)
        numbered = "\n".join(f"{n:>4}| {line}" for n, line in enumerate(lines, start=1))
        note = f"\n[truncated after {MAX_FILE_BYTES} bytes]" if truncated else ""
        return (numbered or "[empty file]") + note

    def file_lines(self, real: Path) -> tuple[list[str], bool]:
        """Lines of a file inside root, capped at MAX_FILE_BYTES. Shared by the read tool and the gate."""
        if not real.is_file():
            raise ToolError("not a file")
        with real.open("rb") as fh:
            data = fh.read(MAX_FILE_BYTES + 1)
        if b"\x00" in data[:8000]:
            raise ToolError("binary file; not read")
        truncated = len(data) > MAX_FILE_BYTES
        text = data[:MAX_FILE_BYTES].decode("utf-8", errors="replace")
        return text.splitlines(), truncated

    def grep(self, text: str, path: str = ".") -> str:
        """Literal, case-insensitive substring search. Regular expressions are not offered."""
        if not isinstance(text, str) or not (2 <= len(text) <= 200):
            raise ToolError("search text must be 2 to 200 characters")
        needle = text.lower()
        top = self.resolve(path)
        files = [top] if top.is_file() else self._files_under(top)
        hits: list[str] = []
        for file_path in files[:MAX_GREP_FILES]:
            try:
                with file_path.open("rb") as fh:
                    raw = fh.read(MAX_FILE_BYTES)
            except OSError:
                continue
            if b"\x00" in raw[:8000]:
                continue
            for number, line in enumerate(raw.decode("utf-8", errors="replace").splitlines(), start=1):
                if needle in line.lower():
                    snippet = line.strip()[:MAX_SNIPPET_CHARS]
                    hits.append(f"{self.rel(file_path)}:{number}: {snippet}")
                    if len(hits) >= MAX_GREP_HITS:
                        return "\n".join(hits) + f"\n[stopped at {MAX_GREP_HITS} hits]"
        return "\n".join(hits) if hits else "[no matches]"

    def _files_under(self, top: Path) -> list[Path]:
        found: list[Path] = []
        for dirpath, dirnames, filenames in os.walk(top, followlinks=False):
            dirnames[:] = [d for d in dirnames if d not in _SKIP_DIRS and not _is_link(Path(dirpath) / d)]
            for name in sorted(filenames):
                full = Path(dirpath) / name
                if not _is_link(full):
                    found.append(full)
        return found
