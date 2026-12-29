"""Checks the explain-repo skill files: frontmatter, and every reference SKILL.md names exists.

These tests read the repo's skill folder only; they write nothing. A missing reference file
is a real failure: in a real session the model read a path that did not exist and went on
without that guidance (see docs/checkpoints/logs/H02-run1-reference-missing.jsonl).
"""

from __future__ import annotations

import re
from pathlib import Path

SKILL_DIR = Path(__file__).resolve().parents[1] / ".claude" / "skills" / "explain-repo"
SKILL_FILE = SKILL_DIR / "SKILL.md"


def _frontmatter(text: str) -> dict[str, str]:
    match = re.match(r"^---\n(.*?)\n---\n", text, re.DOTALL)
    assert match, "SKILL.md must start with a frontmatter block between --- lines"
    fields: dict[str, str] = {}
    for line in match.group(1).splitlines():
        key, sep, value = line.partition(":")
        assert sep, f"bad frontmatter line: {line!r}"
        fields[key.strip()] = value.strip()
    return fields


def test_frontmatter_has_name_and_description_only_in_allowed_form():
    fields = _frontmatter(SKILL_FILE.read_text(encoding="utf-8"))
    assert fields.get("name") == "explain-repo"
    assert set(fields) == {"name", "description"}, "only name and description are used here"
    assert 0 < len(fields["description"]) <= 1024


def test_every_reference_named_in_skill_exists():
    text = SKILL_FILE.read_text(encoding="utf-8")
    named = sorted(set(re.findall(r"references/([\w-]+\.md)", text)))
    assert named, "SKILL.md should point to at least one reference file"
    missing = [name for name in named if not (SKILL_DIR / "references" / name).is_file()]
    assert not missing, f"SKILL.md names reference files that do not exist: {missing}"


def test_reference_files_are_not_empty():
    for path in sorted((SKILL_DIR / "references").glob("*.md")):
        assert path.read_text(encoding="utf-8").strip(), f"{path.name} is empty"
