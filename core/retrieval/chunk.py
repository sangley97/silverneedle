"""Split one text file into chunks. Every chunk keeps its file and its first and last line (1-based, inclusive).

A chunk is made of blocks: a block is a run of lines with no blank line in it. A line that starts with "#"
(a heading) always starts a new block, and a chunk never begins in the middle of a section. Blocks are packed into chunks of at most MAX_CHUNK_CHARS characters. A
block longer than that is cut into windows of whole lines. Line numbers are never changed, so a citation
found through a chunk points at the same line the reader sees in the file.
"""

from __future__ import annotations

import bisect
import datetime
import re
from dataclasses import dataclass

from core.guide.run import plain_text

MAX_CHUNK_CHARS = 600
TITLE_MAX_CHARS = 120
# A file date is read from its first lines only, and only from a line that names it: "date", "updated", "ngày", …
DATE_HEADER_LINES = 30
# The label opens the line (after markdown marks such as "- ", "**" or "#") and is followed by a colon.
_DATE_LABEL = re.compile(r"^[\s#>*_`-]*(?:date|updated|modified|last updated|ngay|cap nhat|ngay cap nhat)\b[^:\n]{0,20}:")
_ISO_DATE = re.compile(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b")
_VN_DATE = re.compile(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b")


@dataclass(frozen=True)
class Chunk:
    file: str  # path relative to the checked folder, with "/" as separator
    start: int  # first line, 1-based
    end: int  # last line, 1-based, inclusive
    text: str  # the lines start..end joined with "\n"
    id: str = ""  # "<file>:<start>-<end>", unique in the folder; set by chunk_lines
    title: str = ""  # the nearest heading at or above the first line; "" when the file has none before it
    date: str | None = None  # "YYYY-MM-DD" when the file names a date in its first lines; None otherwise


def file_date(lines: list[str]) -> str | None:
    """The date the file states about itself, as YYYY-MM-DD, or None. Only a dated line with a label counts.

    A date that does not exist (for example 2024-02-30) is not a date. Nothing is guessed from the file name
    or from a date far down the file.
    """
    for line in lines[:DATE_HEADER_LINES]:
        if not _DATE_LABEL.search(plain_text(line)):
            continue
        for match, order in ((_ISO_DATE.search(line), "ymd"), (_VN_DATE.search(line), "dmy")):
            if match is None:
                continue
            a, b, c = (int(g) for g in match.groups())
            year, month, day = (a, b, c) if order == "ymd" else (c, b, a)
            try:
                return datetime.date(year, month, day).isoformat()
            except ValueError:
                break
    return None


def _headings(lines: list[str]) -> tuple[list[int], list[str]]:
    numbers: list[int] = []
    titles: list[str] = []
    for number, line in enumerate(lines, start=1):
        if _is_heading(line):
            numbers.append(number)
            titles.append(line.lstrip().lstrip("#").strip()[:TITLE_MAX_CHARS])
    return numbers, titles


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
    numbers, titles = _headings(lines)
    date = file_date(lines)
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
    out: list[Chunk] = []
    for start, end in spans:
        at = bisect.bisect_right(numbers, start) - 1  # the last heading that starts at or above this chunk
        title = titles[at] if at >= 0 else ""
        out.append(Chunk(file, start, end, _text(lines, start, end), id=f"{file}:{start}-{end}", title=title, date=date))
    return out
