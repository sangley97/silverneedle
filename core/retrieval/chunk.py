"""Split one text file into chunks. Every chunk keeps its file and its first and last line (1-based, inclusive).

A chunk is made of blocks: a block is a run of lines with no blank line in it. A line that starts with "#"
(a heading) always starts a new block, and a chunk never begins in the middle of a section. Blocks are packed into chunks of at most MAX_CHUNK_CHARS characters. A
block longer than that is cut into windows of whole lines. Line numbers are never changed, so a citation
found through a chunk points at the same line the reader sees in the file.
"""

from __future__ import annotations

from dataclasses import dataclass

MAX_CHUNK_CHARS = 600


@dataclass(frozen=True)
class Chunk:
    file: str  # path relative to the checked folder, with "/" as separator
    start: int  # first line, 1-based
    end: int  # last line, 1-based, inclusive
    text: str  # the lines start..end joined with "\n"


def _is_heading(line: str) -> bool:
    return line.lstrip().startswith("#")


def _blocks(lines: list[str]) -> list[tuple[int, int]]:
    blocks: list[tuple[int, int]] = []
    start: int | None = None
    for number, line in enumerate(lines, start=1):
        if not line.strip():
            if start is not None:
                blocks.append((start, number - 1))
                start = None
            continue
        if _is_heading(line) and start is not None:
            blocks.append((start, number - 1))
            start = None
        if start is None:
            start = number
    if start is not None:
        blocks.append((start, len(lines)))
    return blocks


def _text(lines: list[str], start: int, end: int) -> str:
    return "\n".join(lines[start - 1:end])


def _windows(lines: list[str], start: int, end: int, max_chars: int) -> list[tuple[int, int]]:
    out: list[tuple[int, int]] = []
    window = start
    for number in range(start, end + 1):
        if number > window and len(_text(lines, window, number)) > max_chars:
            out.append((window, number - 1))
            window = number
    out.append((window, end))
    return out


def chunk_lines(file: str, lines: list[str], max_chars: int = MAX_CHUNK_CHARS) -> list[Chunk]:
    spans: list[tuple[int, int]] = []
    current: tuple[int, int] | None = None
    for block_start, block_end in _blocks(lines):
        starts_section = _is_heading(lines[block_start - 1])
        for start, end in _windows(lines, block_start, block_end, max_chars):
            if current is None:
                current = (start, end)
            elif not (starts_section and start == block_start) and len(_text(lines, current[0], end)) <= max_chars:
                current = (current[0], end)
            else:
                spans.append(current)
                current = (start, end)
    if current is not None:
        spans.append(current)
    return [Chunk(file, start, end, _text(lines, start, end)) for start, end in spans]
