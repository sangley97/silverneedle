"""Read-only tools for the investigation loop.

Every path is resolved against one target root. Absolute paths, drive letters, "..",
symlinks, and Windows junctions are refused. File contents are returned as data;
nothing in them is ever treated as an instruction by this module.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from core.scanners.blocked import BlockedFiles, is_blocked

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
        "Read the exact file a warning points to, or a file the warning refers to. Output is one chunk; "
        "a longer file continues from the line named in the chunk note, with start_line.",
    ),
    "grep": ToolSpec(
        "grep",
        "Find other places where the same literal text appears, such as a second copy of a command. "
        "Literal text only, so no regular expression can run up a long search.",
    ),
}

MAX_GREP_FILE_BYTES = 20_000  # grep reads at most this much of each file
MAX_READ_BYTES = 512_000  # read_file and the citation gate read up to this much of a file
DEFAULT_READ_CHARS = 3_500  # numbered text per read_file call; fits the investigator's 4000-char observation
CUT_NOTE_RESERVE = 120  # room kept for the "[line N cut: ...]" note when one line is longer than a chunk
MIN_READ_CHARS = 500
MAX_READ_CHARS = 100_000
MAX_LIST_ENTRIES = 200
MAX_GREP_HITS = 50
MAX_GREP_FILES = 500
MAX_SNIPPET_CHARS = 200
BLOCKED_TOOL_MESSAGE = "the antivirus on this machine blocked this file; it was not read"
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
    read_chars: int = DEFAULT_READ_CHARS  # size of one read_file chunk; the loop's observation limit must be larger
    blocked: BlockedFiles | None = None  # where a file the antivirus blocked is recorded for the run

    def __post_init__(self) -> None:
        object.__setattr__(self, "root", Path(self.root).resolve())
        if not self.root.is_dir():
            raise ValueError("target must be an existing directory")
        if not (MIN_READ_CHARS <= self.read_chars <= MAX_READ_CHARS):
            raise ValueError(f"read_chars must be {MIN_READ_CHARS} to {MAX_READ_CHARS}")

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

    def read_file(self, path: str, start_line: int = 1) -> str:
        """Return one chunk of the file, each line with its number before it, e.g. '  14| text'.

        The chunk holds at most read_chars characters. When the file goes on, the last line says
        where to continue, so the caller can ask for the next chunk with start_line.
        """
        if not isinstance(start_line, int) or isinstance(start_line, bool) or start_line < 1:
            raise ToolError("start_line must be a positive integer")
        real = self.resolve(path)
        lines, truncated = self.file_lines(real)
        if not lines:
            return "[empty file]"
        if start_line > len(lines):
            raise ToolError(f"start_line {start_line} is past the end; the file has {len(lines)} lines")
        out: list[str] = []
        used = 0
        number = start_line
        while number <= len(lines):
            row = f"{number:>4}| {lines[number - 1]}"
            if len(row) > self.read_chars:
                # One line longer than a chunk: show its start, say how much was cut, then go on after it.
                # The rest of the line cannot be read later (the next chunk starts at the next line).
                shown = row[: self.read_chars - CUT_NOTE_RESERVE]
                row = f"{shown} [line {number} cut: {len(row) - len(shown)} characters of this line not shown]"
            if out and used + len(row) + 1 > self.read_chars:
                break
            out.append(row)
            used += len(row) + 1
            number += 1
        text = "\n".join(out)
        if number <= len(lines):
            text += f"\n[clipped: the file continues at line {number}; call read_file again with start_line {number}]"
        elif truncated:
            text += f"\n[the file is longer than {MAX_READ_BYTES} bytes; the rest was not read]"
        return text

    def file_lines(self, real: Path) -> tuple[list[str], bool]:
        """Lines of a file inside root, read up to MAX_READ_BYTES. Shared by the read tool and the gate."""
        try:
            if not real.is_file():
                raise ToolError("not a file")
            with real.open("rb") as fh:
                data = fh.read(MAX_READ_BYTES + 1)
        except OSError as exc:
            if self._blocked(exc, real):
                raise ToolError(BLOCKED_TOOL_MESSAGE) from exc
            raise
        if b"\x00" in data[:8000]:
            raise ToolError("binary file; not read")
        truncated = len(data) > MAX_READ_BYTES
        text = data[:MAX_READ_BYTES].decode("utf-8", errors="replace")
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
                    raw = fh.read(MAX_GREP_FILE_BYTES)
            except OSError as exc:
                self._blocked(exc, file_path)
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

    def _blocked(self, exc: OSError, path: Path) -> bool:
        return self.blocked.check(exc, path) if self.blocked is not None else is_blocked(exc, path)

    def _files_under(self, top: Path) -> list[Path]:
        found: list[Path] = []
        for dirpath, dirnames, filenames in os.walk(top, followlinks=False):
            dirnames[:] = [d for d in dirnames if d not in _SKIP_DIRS and not _is_link(Path(dirpath) / d)]
            for name in sorted(filenames):
                full = Path(dirpath) / name
                if not _is_link(full):
                    found.append(full)
        return found
