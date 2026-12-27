"""Local HTTP API: start a check, stream its events (SSE), stop it, answer approvals.

Listens on 127.0.0.1 only. Every POST checks the Origin header: if a browser
sends one, it must be a localhost origin. Events come from core.events; this
module does not invent state of its own.

Run:  python -m apps.api.main      (writes to runs/events.sqlite3 unless
                                   SILVERNEEDLE_DB is set; port 8765 unless
                                   SILVERNEEDLE_PORT is set)
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import secrets
import socket
import sys
import threading
import uuid
from contextlib import asynccontextmanager
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlsplit

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from fastapi.sse import EventSourceResponse, ServerSentEvent
from pydantic import BaseModel, Field, field_validator
from starlette.concurrency import run_in_threadpool

from core.events import Event, EventError, EventStore
from core.events.store import MAX_SEQ, ConflictError, NotFoundError
from core.workflow.check import RunRef, run_check
from core.workflow.fetch import parse_github_url, remove_tree

HOST = "127.0.0.1"
PORT = int(os.environ.get("SILVERNEEDLE_PORT", "8765"))
DEFAULT_DB = "runs/events.sqlite3"
DEFAULT_RUNS_DIR = "runs"
POLL_SECONDS = 0.5
_LOCAL_HOSTS = {"127.0.0.1", "localhost"}
_SEQ_RE = re.compile(r"^[0-9]{1,19}$")
_RUN_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


ORPHAN_REASON = "API khởi động lại khi lượt đang chạy"


class RunCreate(BaseModel):
    source_url: str = Field(min_length=19, max_length=300)
    kind: Literal["skill", "plugin", "repo"]
    commit: str | None = Field(default=None, max_length=64)

    @field_validator("source_url")
    @classmethod
    def _github_only(cls, value: str) -> str:
        # The same rule the download uses (core.workflow.fetch.parse_github_url). Only public
        # GitHub repos, optionally a /tree/<ref>/<dir> folder. Anything else is a 422 at once.
        parse_github_url(value)
        return value


class ApprovalDecision(BaseModel):
    decision: Literal["approve", "deny"]


def _new_trace_id() -> str:
    return uuid.uuid4().hex


def _new_span_id() -> str:
    return secrets.token_hex(8)


def _event_json(event: Event) -> dict[str, Any]:
    return {
        "seq": event.seq,
        "run_id": event.run_id,
        "trace_id": event.trace_id,
        "span_id": event.span_id,
        "parent_span_id": event.parent_span_id,
        "ts": event.ts,
        "type": event.type,
        "actor": event.actor,
        "schema_version": event.schema_version,
        "data": event.data,
    }


StartWorkflow = Callable[[EventStore, RunRef], None]


def _runs_dir() -> Path:
    return Path(os.environ.get("SILVERNEEDLE_RUNS", DEFAULT_RUNS_DIR))


def _start_in_background(store: EventStore, ref: RunRef) -> None:
    """Run the check on its own thread so the POST returns at once. Each run writes only its own events."""
    runs_dir = _runs_dir()
    thread = threading.Thread(
        target=run_check,
        args=(store, ref),
        kwargs={"runs_dir": runs_dir},
        name=f"check-{ref.run_id}",
        daemon=True,
    )
    thread.start()


def _origin_ok(origin: str | None) -> bool:
    if origin is None:
        return True  # non-browser clients (curl, tests) send no Origin
    parts = urlsplit(origin)
    return parts.scheme == "http" and parts.hostname in _LOCAL_HOSTS


def _status_from_events(events: list[Event]) -> str:
    """Same rule as the store: the last run.finished or run.resumed decides."""
    for e in reversed(events):
        if e.type == "run.resumed":
            return "running"
        if e.type == "run.finished":
            return e.data["status"]
    return "running"


def _snapshot(events: list[Event]) -> dict[str, Any] | None:
    created = next((e for e in events if e.type == "run.created"), None)
    if created is None:
        return None
    # The commit that was actually scanned is known only after the download; before that, the requested one.
    fetched = [e for e in events if e.type == "source.fetched"]
    commit = fetched[-1].data["commit"] if fetched else created.data["commit"]
    resolved = {e.data["approval_id"] for e in events if e.type == "approval.resolved"}
    pending = [
        {"approval_id": e.data["approval_id"], "action": e.data["action"], "reason": e.data["reason"]}
        for e in events
        if e.type == "approval.requested" and e.data["approval_id"] not in resolved
    ]
    return {
        "run_id": created.run_id,
        "trace_id": created.trace_id,
        "status": _status_from_events(events),
        "last_seq": events[-1].seq,
        "source_url": created.data["source_url"],
        "commit": commit,
        "kind": created.data["kind"],
        "pending_approvals": pending,
    }


class PortBusy(RuntimeError):
    """The port is held by another program, or by another copy of the API."""


def bind_port(port: int) -> socket.socket:
    """Hold the port before any startup work. Without SO_REUSEADDR, a second copy cannot bind it on Windows."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.bind((HOST, port))
    except OSError as exc:
        sock.close()
        raise PortBusy(f"cổng {port} đang được dùng") from exc
    return sock


def serve(port: int, app: FastAPI) -> None:
    """Bind the port first, then run the server on that socket. A copy that cannot bind stops here,
    before the lifespan runs, so it never touches runs that belong to the copy that holds the port."""
    import uvicorn

    sock = bind_port(port)
    uvicorn.Server(uvicorn.Config(app, host=HOST, port=port)).run(sockets=[sock])


def _mark_orphans(store: EventStore, runs_dir: Path) -> None:
    """Runs still "running" when this API starts have no worker: fail them and delete their leftover source."""
    for run_id in store.fail_orphaned_runs(ORPHAN_REASON):
        remove_tree(runs_dir / run_id / "source")


def create_app(store: EventStore | None = None, start: StartWorkflow | None = _start_in_background) -> FastAPI:
    """`start` runs the check for a new run. Pass None to create runs without running them (tests)."""
    runs_dir = Path(os.environ.get("SILVERNEEDLE_RUNS", DEFAULT_RUNS_DIR))

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        # Runs at startup of a server that holds the port (serve() binds before it starts).
        await run_in_threadpool(_mark_orphans, app.state.store, runs_dir)
        yield

    app = FastAPI(title="SilverNeedle API", version="0.1.0", lifespan=lifespan)
    app.state.store = store or EventStore(os.environ.get("SILVERNEEDLE_DB", DEFAULT_DB))

    def get_store(request: Request) -> EventStore:
        return request.app.state.store

    def check_origin(origin: str | None = Header(default=None)) -> None:
        if not _origin_ok(origin):
            raise HTTPException(status_code=403, detail="origin not allowed")

    @app.exception_handler(ConflictError)
    async def _conflict(_request: Request, exc: ConflictError) -> JSONResponse:
        return JSONResponse(status_code=409, content={"detail": str(exc)})

    @app.exception_handler(EventError)
    async def _event_error(_request: Request, exc: EventError) -> JSONResponse:
        return JSONResponse(status_code=422, content={"detail": str(exc)})

    @app.post("/api/runs", status_code=201, dependencies=[Depends(check_origin)])
    async def create_run(body: RunCreate, store: EventStore = Depends(get_store)) -> dict[str, Any]:
        run_id = uuid.uuid4().hex
        trace_id = _new_trace_id()
        seq = await run_in_threadpool(
            store.append,
            run_id=run_id,
            type="run.created",
            actor="user",
            data={"source_url": body.source_url, "commit": body.commit, "kind": body.kind},
            trace_id=trace_id,
            span_id=_new_span_id(),
        )
        if start is not None:
            start(store, RunRef(run_id=run_id, trace_id=trace_id, source_url=body.source_url, kind=body.kind))
        return {"run_id": run_id, "trace_id": trace_id, "last_seq": seq}

    @app.get("/api/health")
    async def health() -> dict[str, str]:
        # The launcher uses this to tell a SilverNeedle API from another program on the same port.
        return {"app": "silverneedle", "version": app.version}

    @app.get("/api/runs/{run_id}")
    async def get_run(run_id: str, store: EventStore = Depends(get_store)) -> dict[str, Any]:
        events = await run_in_threadpool(store.run_events, run_id)
        snap = _snapshot(events)
        if snap is None:
            raise HTTPException(status_code=404, detail="run not found")
        return snap

    @app.get("/api/runs/{run_id}/guide")
    async def get_guide(run_id: str, store: EventStore = Depends(get_store)) -> dict[str, Any]:
        """The beginner guide of a run, from the guide step's result.json. Reading it never changes the label."""
        if not _RUN_ID_RE.fullmatch(run_id):
            raise HTTPException(status_code=404, detail="run not found")
        events = await run_in_threadpool(store.run_events, run_id)
        snap = _snapshot(events)
        if snap is None:
            raise HTTPException(status_code=404, detail="run not found")
        path = _runs_dir() / run_id / "guide" / "result.json"
        if not path.is_file():
            if snap["status"] == "running":
                return {"status": "pending", "reason": "Hướng dẫn đang được viết."}
            if snap["status"] == "stopped":
                return {"status": "missing", "reason": "Bạn đã dừng trước khi hướng dẫn viết xong."}
            return {"status": "missing", "reason": "Lượt này không có bước viết hướng dẫn."}
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {"status": "missing", "reason": "Không đọc được file hướng dẫn của lượt này."}

    async def stream_start(
        run_id: str,
        after: int = Query(default=0, ge=0, le=MAX_SEQ),
        last_event_id: str | None = Header(default=None, alias="Last-Event-ID"),
        store: EventStore = Depends(get_store),
    ) -> int:
        """Check the run and the resume point before any bytes are streamed."""
        # Last-Event-ID (sent by the browser only on reconnect) wins over ?after=.
        start = after
        if last_event_id is not None:
            if not _SEQ_RE.match(last_event_id) or int(last_event_id) > MAX_SEQ:
                raise HTTPException(status_code=400, detail="bad Last-Event-ID")
            start = int(last_event_id)
        if await run_in_threadpool(store.last_seq, run_id) == 0:
            raise HTTPException(status_code=404, detail="run not found")
        return start

    @app.get("/api/runs/{run_id}/events", response_class=EventSourceResponse, response_model=None)
    async def stream_events(
        run_id: str,
        start: int = Depends(stream_start),
        store: EventStore = Depends(get_store),
    ) -> AsyncIterator[ServerSentEvent]:
        async for frame in _stream(store, run_id, start):
            yield frame

    @app.post("/api/runs/{run_id}/stop", dependencies=[Depends(check_origin)])
    async def stop_run(run_id: str, store: EventStore = Depends(get_store)) -> dict[str, Any]:
        try:
            result = await run_in_threadpool(store.stop_run, run_id, "bạn đã dừng lượt này")
        except NotFoundError as exc:
            raise HTTPException(status_code=404, detail="run not found") from exc
        return {"run_id": run_id, "status": result.status, "changed": result.changed, "seq": result.seq}

    @app.post("/api/approvals/{approval_id}", dependencies=[Depends(check_origin)])
    async def decide_approval(
        approval_id: str, body: ApprovalDecision, store: EventStore = Depends(get_store)
    ) -> dict[str, Any]:
        try:
            seq = await run_in_threadpool(store.resolve_approval, approval_id, body.decision)
        except NotFoundError as exc:
            raise HTTPException(status_code=404, detail="approval not found") from exc
        return {"approval_id": approval_id, "decision": body.decision, "seq": seq}

    return app


async def _stream(store: EventStore, run_id: str, after: int) -> AsyncIterator[ServerSentEvent]:
    """Replay from `after`, then follow new events until the run is finished and caught up.

    The id field is the seq, so a browser reconnect sends Last-Event-ID and
    resumes with no gap and no duplicate. The type is in the data, not the SSE
    event field, so one onmessage handler gets everything.

    A run.finished in the middle of the log does not close the stream: a run
    that was reopened with run.resumed keeps going. The stream closes only when
    the run is finished at the moment it was checked and nothing is left to send.
    """
    cursor = after
    while True:
        # Check the state BEFORE reading. If it is finished, every event is already
        # committed, so one read after this point sees all of them.
        finished = await run_in_threadpool(store.run_status, run_id) not in (None, "running")
        batch = await run_in_threadpool(store.read_after, run_id, cursor)
        for event in batch:
            cursor = event.seq
            yield ServerSentEvent(data=_event_json(event), id=str(event.seq))
        if not batch:
            if finished:
                return
            await asyncio.sleep(POLL_SECONDS)


def main() -> None:
    try:
        serve(PORT, create_app())
    except PortBusy:
        print(
            f"Cổng {PORT} đang được dùng, API không khởi động. Nếu đó là SilverNeedle đã chạy, "
            "mở trang của nó; nếu là chương trình khác, đóng nó hoặc đặt SILVERNEEDLE_PORT.",
            file=sys.stderr,
        )
        sys.exit(1)


if __name__ == "__main__":
    main()
