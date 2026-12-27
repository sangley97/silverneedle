"""Append-only run log in SQLite.

One table, `events`. Rows are never updated or deleted. The UI, the trace view
and resume all read from here. Connections are opened per call, so the store
is safe to use from FastAPI's worker threads.
"""

from __future__ import annotations

import json
import re
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from pydantic import BaseModel, ValidationError

from core.events.models import EVENT_MODELS, SCHEMA_VERSION

_TRACE_RE = re.compile(r"^[0-9a-f]{32}$")
_SPAN_RE = re.compile(r"^[0-9a-f]{16}$")
_ACTOR_RE = re.compile(r"^(workflow|user|scanner:[a-z0-9_-]+|agent:[a-z0-9_-]+)$")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
    seq            INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id         TEXT    NOT NULL,
    trace_id       TEXT    NOT NULL,
    span_id        TEXT    NOT NULL,
    parent_span_id TEXT,
    ts             TEXT    NOT NULL,
    type           TEXT    NOT NULL,
    actor          TEXT    NOT NULL,
    schema_version INTEGER NOT NULL,
    data           TEXT    NOT NULL
);
CREATE INDEX IF NOT EXISTS events_run_seq ON events (run_id, seq);
"""


class EventError(ValueError):
    """Raised when an event is malformed. Nothing is written."""


@dataclass(frozen=True)
class Event:
    seq: int
    run_id: str
    trace_id: str
    span_id: str
    parent_span_id: str | None
    ts: str
    type: str
    actor: str
    schema_version: int
    data: dict[str, Any]


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


class EventStore:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.executescript(_SCHEMA)

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        """Open, commit on success, and always close (sqlite3's own `with` does not close)."""
        conn = sqlite3.connect(self.path, timeout=10)
        conn.row_factory = sqlite3.Row
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def append(
        self,
        *,
        run_id: str,
        type: str,
        actor: str,
        data: BaseModel | dict[str, Any],
        trace_id: str,
        span_id: str,
        parent_span_id: str | None = None,
        ts: str | None = None,
    ) -> int:
        """Validate and write one event. Returns its seq."""
        model = EVENT_MODELS.get(type)
        if model is None:
            raise EventError(f"unknown event type: {type!r}")
        if not run_id:
            raise EventError("run_id is required")
        if not _TRACE_RE.match(trace_id):
            raise EventError("trace_id must be 32 lowercase hex chars")
        if not _SPAN_RE.match(span_id):
            raise EventError("span_id must be 16 lowercase hex chars")
        if parent_span_id is not None and not _SPAN_RE.match(parent_span_id):
            raise EventError("parent_span_id must be 16 lowercase hex chars")
        if not _ACTOR_RE.match(actor):
            raise EventError(f"invalid actor: {actor!r}")
        try:
            if isinstance(data, BaseModel):
                if not isinstance(data, model):
                    raise EventError(
                        f"{type} needs {model.__name__}, got {data.__class__.__name__}"
                    )
                payload = data.model_dump(mode="json")
            else:
                payload = model.model_validate(data).model_dump(mode="json")
        except ValidationError as exc:
            raise EventError(f"invalid data for {type}: {exc}") from exc

        with self._connect() as conn:
            cur = conn.execute(
                "INSERT INTO events (run_id, trace_id, span_id, parent_span_id, ts, type, "
                "actor, schema_version, data) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    run_id,
                    trace_id,
                    span_id,
                    parent_span_id,
                    ts or _utc_now(),
                    type,
                    actor,
                    SCHEMA_VERSION,
                    json.dumps(payload, ensure_ascii=False, sort_keys=True),
                ),
            )
            return int(cur.lastrowid)

    def read_after(self, run_id: str, after_seq: int = 0, limit: int = 500) -> list[Event]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM events WHERE run_id = ? AND seq > ? ORDER BY seq LIMIT ?",
                (run_id, after_seq, limit),
            ).fetchall()
        return [_row_to_event(r) for r in rows]

    def last_seq(self, run_id: str) -> int:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT COALESCE(MAX(seq), 0) AS s FROM events WHERE run_id = ?", (run_id,)
            ).fetchone()
        return int(row["s"])

    def run_events(self, run_id: str) -> list[Event]:
        """All events of one run, oldest first. For tests and small runs only."""
        out: list[Event] = []
        after = 0
        while True:
            batch = self.read_after(run_id, after, limit=500)
            if not batch:
                return out
            out.extend(batch)
            after = batch[-1].seq

    def find_approval(self, approval_id: str) -> Event | None:
        """The approval.requested event for this id, if any."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM events WHERE type = 'approval.requested' "
                "AND json_extract(data, '$.approval_id') = ? ORDER BY seq LIMIT 1",
                (approval_id,),
            ).fetchone()
        return _row_to_event(row) if row else None

    def approval_resolved(self, approval_id: str) -> bool:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT 1 FROM events WHERE type = 'approval.resolved' "
                "AND json_extract(data, '$.approval_id') = ? LIMIT 1",
                (approval_id,),
            ).fetchone()
        return row is not None


def _row_to_event(row: sqlite3.Row) -> Event:
    return Event(
        seq=row["seq"],
        run_id=row["run_id"],
        trace_id=row["trace_id"],
        span_id=row["span_id"],
        parent_span_id=row["parent_span_id"],
        ts=row["ts"],
        type=row["type"],
        actor=row["actor"],
        schema_version=row["schema_version"],
        data=json.loads(row["data"]),
    )
