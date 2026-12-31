"""What the README of the checkout says about certificates. Text only; nothing is followed from it here.

A Best Practices badge counts as the repository's own claim only when it is a badge image in the introduction
(before the first sub-heading), outside lists, tables and code, on a line that does not link to another
repository. Anything else may only mention another project.

Every pattern is linear in the line length, and at most README_MAX_BYTES are read.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

README_MAX_BYTES = 200_000
README_NAMES = ("readme.md", "readme", "readme.markdown", "readme.rst", "readme.txt")
BADGES_MAX = 3

_PROJECT = re.compile(
    r"(?:bestpractices\.dev|bestpractices\.coreinfrastructure\.org)/(?:[a-z_-]{2,7}/)?projects/(\d{1,7})(?!\d)(/badge)?",
    re.IGNORECASE,
)
_GITHUB_REPO = re.compile(r"github\.com/([A-Za-z0-9-]{1,39})/([A-Za-z0-9_.-]{1,100})", re.IGNORECASE)
_LIST_ITEM = re.compile(r"\s{0,8}(?:[-*+]|\d{1,3}[.)])\s")
_SUB_HEADING = re.compile(r"\s{0,3}(?:#{2,6}\s|<h[2-6])", re.IGNORECASE)
_UNCHECKABLE = (
    ("SOC 2", re.compile(r"\bSOC[ -]?2\b")),
    ("ISO 27001", re.compile(r"\bISO(?:/IEC)?[ -]?27001\b")),
)


@dataclass(frozen=True)
class Claims:
    badges: tuple[tuple[str, bool], ...]  # (project number, the repository claims it as its own)
    uncheckable: tuple[str, ...]  # named certificates that have no public place to check


def read_readme(checkout: Path) -> str:
    """The README at the root of the checkout, or "" when there is none that is a regular file."""
    try:
        found = {p.name.lower(): p for p in checkout.iterdir()}
        for name in README_NAMES:
            path = found.get(name)
            if path is not None and not path.is_symlink() and path.is_file():
                with path.open("rb") as handle:
                    return handle.read(README_MAX_BYTES).decode("utf-8", errors="replace")
    except OSError:
        pass
    return ""


def claims(text: str, own_repos: set[str]) -> Claims:
    """`own_repos` are the "owner/repo" names (lower case) that a link on a badge line may point to."""
    badges: dict[str, bool] = {}
    intro, fenced, previous = True, False, ""
    for line in text.splitlines():
        if line.lstrip().startswith(("```", "~~~")):
            fenced = not fenced
            continue
        if not fenced and _SUB_HEADING.match(line):
            intro = False
        context = f"{previous} {line}" if line.lstrip().lower().startswith("<img") else line
        for match in _PROJECT.finditer(line):
            own = (
                bool(match.group(2))
                and intro
                and not fenced
                and not _LIST_ITEM.match(line)
                and not line.lstrip().startswith("|")
                and " | " not in line
                and all(f"{o}/{r.removesuffix('.git')}".lower() in own_repos
                        for o, r in _GITHUB_REPO.findall(context))
            )
            badges[match.group(1)] = badges.get(match.group(1), False) or own
        previous = line
    if sum(badges.values()) > 1:  # several badges in the introduction is a list, not one claim
        badges = dict.fromkeys(badges, False)
    ordered = sorted(badges.items(), key=lambda item: not item[1])[:BADGES_MAX]
    named = tuple(name for name, pattern in _UNCHECKABLE if pattern.search(text))
    return Claims(tuple(ordered), named)
