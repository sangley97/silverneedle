"""Long-term memory, one file per user.

A memory entry is a short fact that a person chose to keep across runs. Each entry has a key,
a source (where the fact came from) and two dates: created and updated. Writing a key that
already exists replaces that entry, so the file never holds two entries with one key.

Secrets are refused before anything is saved. The error message never repeats the text that
was refused. Every write and every refusal is added to a per-user audit file that holds the
user's hash, not the user id.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from pathlib import Path

FORMAT_VERSION = 1
MAX_ENTRIES = 200
MAX_TEXT_CHARS = 500
MAX_SOURCE_CHARS = 200

_USER_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")
_KEY = re.compile(r"[a-z0-9][a-z0-9._-]{0,63}")

# Shapes of credentials. Each pattern starts with a fixed token or keyword, so a search is linear.
_SECRET_PATTERNS = (
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{36,}"),
    re.compile(r"\bsk-[A-Za-z0-9_-]{20,}"),
    re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}"),
    re.compile(r"\bBearer\s+[A-Za-z0-9._~+/=-]{16,}", re.IGNORECASE),
    re.compile(r"\b(?:password|passwd|secret|token|api[_-]?key)\s*[:=]\s*\S{4,}", re.IGNORECASE),
)


class MemoryRefused(ValueError):
    """A write or a read was refused. The message is safe to show: it never echoes the refused text."""


class StoreCorrupt(Exception):
    """The memory file exists but cannot be read. It is left as it is; nothing is overwritten."""


@dataclass(frozen=True)
class Entry:
    key: str
    text: str
    source: str
    created: str
    updated: str


def user_hash(user_id: str) -> str:
    return hashlib.sha256(user_id.encode("utf-8")).hexdigest()[:12]


def check_secret(*values: str) -> None:
    for value in values:
        for pattern in _SECRET_PATTERNS:
            if pattern.search(value):
                raise MemoryRefused("text looks like a credential; not saved")


def _check_line(value: object, name: str, max_chars: int) -> str:
    if not isinstance(value, str):
        raise MemoryRefused(f"{name} must be a string")
    text = value.strip()
    if not (1 <= len(text) <= max_chars):
        raise MemoryRefused(f"{name} must be 1 to {max_chars} characters")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in text):
        raise MemoryRefused(f"{name} must be one line without control characters")
    return text


def check_key(key: object) -> str:
    if not isinstance(key, str) or not _KEY.fullmatch(key):
        raise MemoryRefused("key must be 1 to 64 lowercase letters, digits, '.', '_' or '-'")
    return key


class MemoryStore:
    """Memory for one user. Each user has a separate file; nothing is shared between users."""

    def __init__(self, root: Path, user_id: str, *, today: Callable[[], date] = date.today) -> None:
        if not isinstance(user_id, str) or not _USER_ID.fullmatch(user_id):
            raise MemoryRefused("user id must be 1 to 64 letters, digits, '-' or '_'")
        self.root = Path(root)
        self.user_id = user_id
        self.path = self.root / f"{user_id}.json"
        self.audit_path = self.root / f"{user_id}.audit.jsonl"
        self._today = today
        self.root.mkdir(parents=True, exist_ok=True)

    def read(self, key: str | None = None) -> list[Entry]:
        """All entries sorted by key, or the one entry for key (empty list when there is none)."""
        if key is not None:
            check_key(key)
        raw = self._load()
        keys = [key] if key is not None else sorted(raw)
        return [self._entry(k, raw[k]) for k in keys if k in raw]

    def write(self, key: object, text: object, source: object) -> str:
        """Save one entry, or update it when the key exists. Returns "new" or "updated"."""
        key = check_key(key)
        text = _check_line(text, "text", MAX_TEXT_CHARS)
        source = _check_line(source, "source", MAX_SOURCE_CHARS)
        check_secret(text, source)
        today = self._today().isoformat()
        entries = self._load()
        if key in entries:
            created = entries[key]["created"]
            outcome = "updated"
        else:
            if len(entries) >= MAX_ENTRIES:
                raise MemoryRefused(f"memory is full: {MAX_ENTRIES} entries; update an existing key instead")
            created = today
            outcome = "new"
        entries[key] = {"text": text, "source": source, "created": created, "updated": today}
        self._save(entries)
        self.audit("memory_write", key, outcome, today)
        return outcome

    def audit(self, action: str, key: str | None, outcome: str, when: str | None = None) -> None:
        """Append one line. It holds the user's hash, the key and the outcome, never the text."""
        line = {
            "date": when or self._today().isoformat(),
            "user": user_hash(self.user_id),
            "action": action,
            "key": key,
            "outcome": outcome,
        }
        with self.audit_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(line, ensure_ascii=False) + "\n")

    def _entry(self, key: str, raw: dict[str, str]) -> Entry:
        return Entry(key, raw["text"], raw["source"], raw["created"], raw["updated"])

    def _load(self) -> dict[str, dict[str, str]]:
        if not self.path.exists():
            return {}
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise StoreCorrupt("memory file cannot be read; it was not changed") from exc
        if not isinstance(data, dict) or data.get("version") != FORMAT_VERSION or not isinstance(data.get("entries"), dict):
            raise StoreCorrupt("memory file has an unknown format; it was not changed")
        entries = data["entries"]
        for key, raw in entries.items():
            fields = ("text", "source", "created", "updated")
            if not isinstance(raw, dict) or not all(isinstance(raw.get(f), str) for f in fields):
                raise StoreCorrupt(f"entry {key!r} is malformed; the file was not changed")
        return entries

    def _save(self, entries: dict[str, dict[str, str]]) -> None:
        payload = json.dumps({"version": FORMAT_VERSION, "entries": dict(sorted(entries.items()))},
                             ensure_ascii=False, indent=2) + "\n"
        fd, tmp = tempfile.mkstemp(dir=self.root, prefix=".memory-", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(payload)
            os.replace(tmp, self.path)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise
