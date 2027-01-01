"""A memory write that waits for the person's approval.

The proposal lives in the folder of the question that asked for it, not in the event log: a question is asked after
the run has finished, and a finished run takes no more events. Only this module writes the memory, and only from the
proposal saved on this machine; nothing the browser sends is written.

A proposal is decided once. The key and text are removed from the file as soon as it is approved, rejected, or older
than LIFETIME. Deciding is serialised by one lock, which covers one process; the API is the only writer.
"""

from __future__ import annotations

import json
import threading
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

from core.harness.loop import Mode
from core.harness.runstore import RunStoreError, read_text, write_json_atomic
from core.memory.store import MemoryStore, user_stem
from core.memory.tools import ORIGIN_USER, call_memory_tool

FILE_NAME = "proposal.json"
LIFETIME = timedelta(hours=24)
PENDING = "pending"
REJECTED = "rejected"
EXPIRED = "expired"
APPROVE = "approve"
DENY = "deny"

_LOCK = threading.Lock()


class NoProposal(Exception):
    """This question has no proposal that can be read."""


class NotOwner(Exception):
    """The proposal belongs to another browser."""


class AlreadyDecided(Exception):
    """The proposal was approved or rejected before."""


class ProposalExpired(Exception):
    """The proposal waited longer than LIFETIME, so it was dropped."""


@dataclass(frozen=True)
class Proposal:
    key: str
    text: str
    source: str


def _now() -> datetime:
    return datetime.now(timezone.utc)


def save(qa_dir: Path, user_id: str, proposal: Proposal, *, now: datetime | None = None) -> None:
    write_json_atomic(qa_dir / FILE_NAME, {
        "owner": user_stem(user_id),
        "state": PENDING,
        "created_at": (now or _now()).isoformat(),
        "key": proposal.key,
        "text": proposal.text,
        "source": proposal.source,
    })


def _load(qa_dir: Path) -> dict[str, str]:
    try:
        row = json.loads(read_text(qa_dir / FILE_NAME))
    except (OSError, ValueError, RunStoreError) as exc:
        raise NoProposal() from exc
    if not isinstance(row, dict) or not all(isinstance(row.get(f), str) for f in ("owner", "state", "created_at")):
        raise NoProposal()
    if row["state"] == PENDING and not all(isinstance(row.get(f), str) for f in ("key", "text", "source")):
        raise NoProposal()
    return row


def _close(qa_dir: Path, row: dict[str, str], state: str) -> None:
    """Keep who it belonged to and what happened; drop the key, the text and the source."""
    write_json_atomic(qa_dir / FILE_NAME,
                      {"owner": row["owner"], "state": state, "created_at": row["created_at"]})


def _is_old(row: dict[str, str], now: datetime) -> bool:
    try:
        return now - datetime.fromisoformat(row["created_at"]) >= LIFETIME
    except (ValueError, TypeError):
        return True  # a date that cannot be read is never kept waiting


def _expire(qa_dir: Path, row: dict[str, str], memory_root: Path, now: datetime) -> dict[str, str]:
    """Called with the lock held. Drops a proposal that waited too long."""
    if row["state"] != PENDING or not _is_old(row, now):
        return row
    _close(qa_dir, row, EXPIRED)
    # The owner is stored hashed, so the audit line goes to the file of that hash without the id itself.
    MemoryStore.audit_by_stem(memory_root, row["owner"], "memory_approval", row.get("key"), EXPIRED)
    return {**row, "state": EXPIRED}


def view(qa_dir: Path, memory_root: Path, user_id: str | None, *, now: datetime | None = None) -> tuple[str, Proposal | None]:
    """(state, proposal) for one question, or ("", None) when it has none.

    The proposal is returned only while it is pending and only to the browser that asked.
    """
    with _LOCK:
        try:
            row = _expire(qa_dir, _load(qa_dir), memory_root, now or _now())
        except (NoProposal, OSError, RunStoreError):
            return "", None
    if row["state"] != PENDING or user_id is None or row["owner"] != user_stem(user_id):
        return row["state"], None
    return PENDING, Proposal(row["key"], row["text"], row["source"])


def decide(qa_dir: Path, memory_root: Path, user_id: str, decision: str, *, now: datetime | None = None) -> str:
    """Approve or reject the saved proposal, once. Returns the outcome text.

    When the write itself fails (the memory file is locked, or the memory is full) the proposal stays pending.
    """
    if decision not in (APPROVE, DENY):
        raise ValueError("decision must be approve or deny")
    with _LOCK:
        row = _load(qa_dir)
        if row["owner"] != user_stem(user_id):
            raise NotOwner()
        row = _expire(qa_dir, row, memory_root, now or _now())
        if row["state"] == EXPIRED:
            raise ProposalExpired()
        if row["state"] != PENDING:
            raise AlreadyDecided()
        store = MemoryStore(memory_root, user_id)
        if decision == DENY:
            store.audit("memory_approval", row["key"], REJECTED)
            _close(qa_dir, row, REJECTED)
            return REJECTED
        # The person pressed approve, so the code that received the press sets the origin.
        outcome = call_memory_tool(
            store, "memory_write", {"key": row["key"], "text": row["text"], "source": row["source"]},
            mode=Mode.EXECUTE, granted=frozenset({"memory_write"}), origin=ORIGIN_USER,
        )
        store.audit("memory_approval", row["key"], "approved")
        _close(qa_dir, row, outcome)
        return outcome


def expire_all(runs_dir: Path, memory_root: Path, *, now: datetime | None = None) -> int:
    """Drop every proposal that waited longer than LIFETIME. Returns the count."""
    dropped = 0
    moment = now or _now()
    for path in runs_dir.glob(f"*/qa/*/{FILE_NAME}"):
        with _LOCK:
            try:
                row = _load(path.parent)
                if _expire(path.parent, row, memory_root, moment) is not row:
                    dropped += 1
            except (NoProposal, OSError, RunStoreError):
                continue
    return dropped
