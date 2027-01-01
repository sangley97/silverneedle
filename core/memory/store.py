"""Long-term memory, one file per user.

A memory entry is a short fact that a person chose to keep across runs. Each entry has a key,
a source (where the fact came from) and two dates: created and updated. Writing a key that
already exists replaces that entry, so the file never holds two entries with one key.

Secrets are refused before anything is saved, in the key as well as the text and the source.
The error message never repeats the refused text. Audit lines never hold a key that is not a
valid key or that looks like a credential.

Each user's files are named by a SHA-256 of the user id, so ids that differ only in letter case
(or that are reserved names on Windows) never share a file. Reads and writes of one file are
serialised with a lock, so concurrent writers cannot lose or corrupt entries. The lock covers
one process; two processes writing one memory folder at once are not covered.
"""

from __future__ import annotations

import hashlib
import json
import re
import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from core.harness.runstore import RunStoreError, read_text, write_text_atomic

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

_LOCKS: dict[str, threading.RLock] = {}
_LOCKS_GUARD = threading.Lock()


class MemoryRefused(ValueError):
    """A write or a read was refused. The message is safe to show: it never echoes the refused text."""


class StoreCorrupt(Exception):
    """The memory file exists but cannot be read. It is left as it is; nothing is overwritten."""


class StoreBusy(Exception):
    """The memory file is locked by another program. Nothing was changed."""


@dataclass(frozen=True)
class Entry:
    key: str
    text: str
    source: str
    created: str
    updated: str


def user_stem(user_id: str) -> str:
    return hashlib.sha256(user_id.encode("utf-8")).hexdigest()


def user_hash(user_id: str) -> str:
    return user_stem(user_id)[:12]


def looks_secret(*values: str) -> bool:
    return any(pattern.search(value) for value in values for pattern in _SECRET_PATTERNS)


def check_secret(*values: str) -> None:
    if looks_secret(*values):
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
    check_secret(key)
    return key


def check_entry(key: object, text: object, source: object) -> tuple[str, str, str]:
    """The checks a write makes on its input, without writing. Returns the cleaned values."""
    key = check_key(key)
    text = _check_line(text, "text", MAX_TEXT_CHARS)
    source = _check_line(source, "source", MAX_SOURCE_CHARS)
    check_secret(text, source)
    return key, text, source


def _loggable_key(key: object) -> str | None:
    """The key as it may appear in the audit file, or None when it is not a valid key or looks like a credential."""
    if not isinstance(key, str) or not _KEY.fullmatch(key) or looks_secret(key):
        return None
    return key


def _lock_for(path: Path) -> threading.RLock:
    name = str(path.resolve())
    with _LOCKS_GUARD:
        return _LOCKS.setdefault(name, threading.RLock())


def _append_audit(path: Path, user: str, action: str, key: object, outcome: str, when: str) -> None:
    line = {"date": when, "user": user, "action": action, "key": _loggable_key(key), "outcome": outcome}
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(line, ensure_ascii=False) + "\n")


class MemoryStore:
    """Memory for one user. Each user has separate files; nothing is shared between users."""

    def __init__(self, root: Path, user_id: str, *, today: Callable[[], date] = date.today) -> None:
        if not isinstance(user_id, str) or not _USER_ID.fullmatch(user_id):
            raise MemoryRefused("user id must be 1 to 64 letters, digits, '-' or '_'")
        self.root = Path(root)
        self.user_id = user_id
        stem = user_stem(user_id)
        self.path = self.root / f"{stem}.json"
        self.audit_path = self.root / f"{stem}.audit.jsonl"
        self._today = today
        self._lock = _lock_for(self.path)
        self.root.mkdir(parents=True, exist_ok=True)

    def read(self, key: str | None = None) -> list[Entry]:
        """All entries sorted by key, or the one entry for key (empty list when there is none)."""
        if key is not None:
            check_key(key)
        with self._lock:
            raw = self._load()
        keys = [key] if key is not None else sorted(raw)
        return [self._entry(k, raw[k]) for k in keys if k in raw]

    def write(self, key: object, text: object, source: object) -> str:
        """Save one entry, or update it when the key exists. Returns "new" or "updated"."""
        key, text, source = check_entry(key, text, source)
        with self._lock:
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

    def delete(self, key: object) -> bool:
        """Remove one entry. Returns False when there is no such key."""
        key = check_key(key)
        with self._lock:
            entries = self._load()
            if key not in entries:
                self.audit("memory_delete", key, "not found")
                return False
            del entries[key]
            self._save(entries)
            self.audit("memory_delete", key, "deleted")
        return True

    def audit(self, action: str, key: object, outcome: str, when: str | None = None) -> None:
        """Append one line: the user's hash, the action, the key (only when valid) and the outcome. Never the text."""
        with self._lock:
            _append_audit(self.audit_path, user_hash(self.user_id), action, key, outcome,
                          when or self._today().isoformat())

    @staticmethod
    def audit_by_stem(root: Path, stem: str, action: str, key: object, outcome: str) -> None:
        """The same line for a caller that holds only the hash of the user id (user_stem)."""
        if not re.fullmatch(r"[0-9a-f]{64}", stem):
            return
        root = Path(root)
        root.mkdir(parents=True, exist_ok=True)
        with _lock_for(root / f"{stem}.json"):
            _append_audit(root / f"{stem}.audit.jsonl", stem[:12], action, key, outcome, date.today().isoformat())

    def _entry(self, key: str, raw: dict[str, str]) -> Entry:
        return Entry(key, raw["text"], raw["source"], raw["created"], raw["updated"])

    def _load(self) -> dict[str, dict[str, str]]:
        if not self.path.exists():
            return {}
        try:
            data = json.loads(read_text(self.path))
        except RunStoreError as exc:
            raise StoreBusy("memory file is locked by another program; nothing was changed") from exc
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
        try:
            write_text_atomic(self.path, payload)
        except RunStoreError as exc:
            raise StoreBusy("memory file is locked by another program; nothing was changed") from exc
