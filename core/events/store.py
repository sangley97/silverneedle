"""Append-only run log in SQLite.

One table, `events`. Rows are never updated or deleted. The UI, the trace view
and resume all read from here. Connections are opened per call, so the store
is safe to use from FastAPI's worker threads.
"""

from __future__ import annotations

import json
import re
import secrets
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
_ACTOR_RE = re.compile(r"^(workflow|user|scanner:[a-z0-9_-]+|agent:[a-z0-9_-]+(:[0-9]+)?)$")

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


MAX_SEQ = 2**63 - 1  # SQLite INTEGER limit; larger cursors are rejected by the API.

# The event types that decide a library row: who started the run, how it ended (or was reopened),
# which commit was scanned, and the verdict.
LIBRARY_EVENT_TYPES = ("run.created", "run.resumed", "run.finished", "source.fetched", "verdict.decided")


class EventError(ValueError):
    """Raised when an event is malformed. Nothing is written."""


class ConflictError(EventError):
    """The write is valid but the run's state forbids it (finished run, decided approval)."""


class NotFoundError(LookupError):
    """No run or approval with this id."""


@dataclass(frozen=True)
class StopResult:
    changed: bool
    status: str
    seq: int | None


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
    def _write(self) -> Iterator[sqlite3.Connection]:
        """One write transaction. BEGIN IMMEDIATE takes the write lock before any check,
        so a check and the write that follows it cannot interleave with another writer."""
        conn = sqlite3.connect(self.path, timeout=10, isolation_level=None)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("BEGIN IMMEDIATE")
            try:
                yield conn
            except BaseException:
                conn.execute("ROLLBACK")
                raise
            conn.execute("COMMIT")
        finally:
            conn.close()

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

        with self._write() as conn:
            return _insert(
                conn,
                run_id=run_id,
                type=type,
                actor=actor,
                payload=payload,
                trace_id=trace_id,
                span_id=span_id,
                parent_span_id=parent_span_id,
                ts=ts,
            )

    def stop_run(self, run_id: str, reason: str) -> StopResult:
        """Write run.finished(stopped) only if the run is still running. Check and write
        share one transaction, so concurrent stops write at most one event."""
        with self._write() as conn:
            created = conn.execute(
                "SELECT trace_id FROM events WHERE run_id = ? AND type = 'run.created' LIMIT 1",
                (run_id,),
            ).fetchone()
            if created is None:
                raise NotFoundError(run_id)
            status = _run_status(conn, run_id)
            if status != "running":
                return StopResult(changed=False, status=status, seq=None)
            seq = _insert(
                conn,
                run_id=run_id,
                type="run.finished",
                actor="user",
                payload={"status": "stopped", "reason": reason},
                trace_id=created["trace_id"],
                span_id=_new_span_id(),
            )
            return StopResult(changed=True, status="stopped", seq=seq)

    def fail_orphaned_runs(self, reason: str) -> list[str]:
        """Mark every run still `running` as failed with `reason`. Called when the API starts:
        a run that was running then has no worker any more. Returns the run ids it changed."""
        changed: list[str] = []
        with self._write() as conn:
            rows = conn.execute(
                "SELECT run_id, trace_id FROM events WHERE type = 'run.created' ORDER BY seq"
            ).fetchall()
            for row in rows:
                if _run_status(conn, row["run_id"]) != "running":
                    continue
                _insert(
                    conn,
                    run_id=row["run_id"],
                    type="run.finished",
                    actor="system",
                    payload={"status": "failed", "reason": reason},
                    trace_id=row["trace_id"],
                    span_id=_new_span_id(),
                )
                changed.append(row["run_id"])
        return changed

    def resolve_approval(self, approval_id: str, decision: str) -> int:
        """Record approve/deny once. Refused if already decided or the run is finished."""
        if decision not in ("approve", "deny"):
            raise EventError(f"invalid decision: {decision!r}")
        with self._write() as conn:
            row = conn.execute(
                "SELECT * FROM events WHERE type = 'approval.requested' "
                "AND json_extract(data, '$.approval_id') = ? ORDER BY seq LIMIT 1",
                (approval_id,),
            ).fetchone()
            if row is None:
                raise NotFoundError(approval_id)
            requested = _row_to_event(row)
            decided = conn.execute(
                "SELECT 1 FROM events WHERE type = 'approval.resolved' "
                "AND json_extract(data, '$.approval_id') = ? LIMIT 1",
                (approval_id,),
            ).fetchone()
            if decided is not None:
                raise ConflictError("approval already resolved")
            if _run_status(conn, requested.run_id) != "running":
                raise ConflictError("run already finished")
            return _insert(
                conn,
                run_id=requested.run_id,
                type="approval.resolved",
                actor="user",
                payload={
                    "approval_id": approval_id,
                    "action": requested.data["action"],
                    "reason": requested.data["reason"],
                    "decision": decision,
                },
                trace_id=requested.trace_id,
                span_id=_new_span_id(),
                parent_span_id=requested.span_id,
            )

    def run_status(self, run_id: str) -> str | None:
        """running, done, failed, stopped, or None if the run has no events."""
        with self._connect() as conn:
            if self.last_seq_in(conn, run_id) == 0:
                return None
            return _run_status(conn, run_id)

    def last_seq_in(self, conn: sqlite3.Connection, run_id: str) -> int:
        row = conn.execute(
            "SELECT COALESCE(MAX(seq), 0) AS s FROM events WHERE run_id = ?", (run_id,)
        ).fetchone()
        return int(row["s"])

    def read_after(self, run_id: str, after_seq: int = 0, limit: int = 500) -> list[Event]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM events WHERE run_id = ? AND seq > ? ORDER BY seq LIMIT ?",
                (run_id, after_seq, limit),
            ).fetchall()
        return [_row_to_event(r) for r in rows]

    def library_events(self) -> dict[str, list[Event]]:
        """Only the events the library needs (start, end, source, verdict) of every run, grouped by run.
        Read-only: one SELECT, nothing is written. Each run's list keeps the seq order."""
        placeholders = ",".join("?" for _ in LIBRARY_EVENT_TYPES)
        with self._connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM events WHERE type IN ({placeholders}) ORDER BY seq",
                LIBRARY_EVENT_TYPES,
            ).fetchall()
        grouped: dict[str, list[Event]] = {}
        for row in rows:
            grouped.setdefault(row["run_id"], []).append(_row_to_event(row))
        return grouped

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


def _new_span_id() -> str:
    return secrets.token_hex(8)


def _run_status(conn: sqlite3.Connection, run_id: str) -> str:
    """The state after the last lifecycle event. run.resumed reopens the run."""
    row = conn.execute(
        "SELECT type, data FROM events WHERE run_id = ? AND type IN ('run.finished', 'run.resumed') "
        "ORDER BY seq DESC LIMIT 1",
        (run_id,),
    ).fetchone()
    if row is None or row["type"] == "run.resumed":
        return "running"
    return json.loads(row["data"])["status"]


def _insert(
    conn: sqlite3.Connection,
    *,
    run_id: str,
    type: str,
    actor: str,
    payload: BaseModel | dict[str, Any],
    trace_id: str,
    span_id: str,
    parent_span_id: str | None = None,
    ts: str | None = None,
) -> int:
    """Insert one already-validated event. Must run inside EventStore._write()."""
    model = EVENT_MODELS[type]
    if isinstance(payload, BaseModel):
        data = payload.model_dump(mode="json")
    else:
        data = model.model_validate(payload).model_dump(mode="json")

    seen = conn.execute("SELECT COUNT(*) AS n FROM events WHERE run_id = ?", (run_id,)).fetchone()["n"]
    last = conn.execute(
        "SELECT type FROM events WHERE run_id = ? AND type IN ('run.finished', 'run.resumed') "
        "ORDER BY seq DESC LIMIT 1",
        (run_id,),
    ).fetchone()
    finished = last is not None and last["type"] == "run.finished"
    if type == "run.created":
        if seen:
            raise ConflictError("run already exists")
    elif type == "run.resumed":
        if not finished or _run_status(conn, run_id) not in ("failed", "stopped"):
            raise ConflictError("run.resumed only reopens a failed or stopped run")
    elif finished:
        # After run.finished nothing may be written except run.resumed.
        raise ConflictError("run already finished; only run.resumed may follow")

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
            json.dumps(data, ensure_ascii=False, sort_keys=True),
        ),
    )
    return int(cur.lastrowid)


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
