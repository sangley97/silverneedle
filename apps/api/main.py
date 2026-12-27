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
import os
import secrets
import uuid
from collections.abc import AsyncIterator
from typing import Any, Literal
from urllib.parse import urlsplit

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse
from fastapi.sse import EventSourceResponse, ServerSentEvent
from pydantic import BaseModel, Field, field_validator
from starlette.concurrency import run_in_threadpool

from core.events import Event, EventError, EventStore

HOST = "127.0.0.1"
PORT = int(os.environ.get("SILVERNEEDLE_PORT", "8765"))
DEFAULT_DB = "runs/events.sqlite3"
POLL_SECONDS = 0.5
_LOCAL_HOSTS = {"127.0.0.1", "localhost"}
_GITHUB_PREFIX = "https://github.com/"


class RunCreate(BaseModel):
    source_url: str = Field(min_length=len(_GITHUB_PREFIX) + 3, max_length=300)
    kind: Literal["skill", "plugin", "repo"]
    commit: str | None = Field(default=None, max_length=64)

    @field_validator("source_url")
    @classmethod
    def _github_only(cls, value: str) -> str:
        # Only public GitHub URLs for now. Private repos are out of scope.
        if not value.startswith(_GITHUB_PREFIX) or any(c.isspace() for c in value):
            raise ValueError("source_url must be a https://github.com/ URL")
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


def _origin_ok(origin: str | None) -> bool:
    if origin is None:
        return True  # non-browser clients (curl, tests) send no Origin
    parts = urlsplit(origin)
    return parts.scheme == "http" and parts.hostname in _LOCAL_HOSTS


def _snapshot(events: list[Event]) -> dict[str, Any] | None:
    created = next((e for e in events if e.type == "run.created"), None)
    if created is None:
        return None
    finished = next((e for e in reversed(events) if e.type == "run.finished"), None)
    resolved = {e.data["approval_id"] for e in events if e.type == "approval.resolved"}
    pending = [
        {"approval_id": e.data["approval_id"], "action": e.data["action"], "reason": e.data["reason"]}
        for e in events
        if e.type == "approval.requested" and e.data["approval_id"] not in resolved
    ]
    return {
        "run_id": created.run_id,
        "trace_id": created.trace_id,
        "status": finished.data["status"] if finished else "running",
        "last_seq": events[-1].seq,
        "source_url": created.data["source_url"],
        "commit": created.data["commit"],
        "kind": created.data["kind"],
        "pending_approvals": pending,
    }


def create_app(store: EventStore | None = None) -> FastAPI:
    app = FastAPI(title="SilverNeedle API", version="0.1.0")
    app.state.store = store or EventStore(os.environ.get("SILVERNEEDLE_DB", DEFAULT_DB))

    def get_store(request: Request) -> EventStore:
        return request.app.state.store

    def check_origin(origin: str | None = Header(default=None)) -> None:
        if not _origin_ok(origin):
            raise HTTPException(status_code=403, detail="origin not allowed")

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
        return {"run_id": run_id, "trace_id": trace_id, "last_seq": seq}

    @app.get("/api/runs/{run_id}")
    async def get_run(run_id: str, store: EventStore = Depends(get_store)) -> dict[str, Any]:
        events = await run_in_threadpool(store.run_events, run_id)
        snap = _snapshot(events)
        if snap is None:
            raise HTTPException(status_code=404, detail="run not found")
        return snap

    async def stream_start(
        run_id: str,
        after: int = 0,
        last_event_id: str | None = Header(default=None, alias="Last-Event-ID"),
        store: EventStore = Depends(get_store),
    ) -> int:
        """Check the run and the resume point before any bytes are streamed."""
        # Last-Event-ID (sent by the browser on reconnect) wins over ?after=.
        start = after
        if last_event_id is not None:
            try:
                start = int(last_event_id)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail="bad Last-Event-ID") from exc
        if start < 0:
            raise HTTPException(status_code=400, detail="after must be >= 0")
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
        events = await run_in_threadpool(store.run_events, run_id)
        snap = _snapshot(events)
        if snap is None:
            raise HTTPException(status_code=404, detail="run not found")
        if snap["status"] != "running":
            return {"run_id": run_id, "status": snap["status"], "changed": False}
        # The API writes the terminal event so the UI sees it at once. The runner
        # must check for run.finished before writing its own.
        seq = await run_in_threadpool(
            store.append,
            run_id=run_id,
            type="run.finished",
            actor="user",
            data={"status": "stopped", "reason": "stopped by user"},
            trace_id=snap["trace_id"],
            span_id=_new_span_id(),
        )
        return {"run_id": run_id, "status": "stopped", "changed": True, "seq": seq}

    @app.post("/api/approvals/{approval_id}", dependencies=[Depends(check_origin)])
    async def decide_approval(
        approval_id: str, body: ApprovalDecision, store: EventStore = Depends(get_store)
    ) -> dict[str, Any]:
        requested = await run_in_threadpool(store.find_approval, approval_id)
        if requested is None:
            raise HTTPException(status_code=404, detail="approval not found")
        if await run_in_threadpool(store.approval_resolved, approval_id):
            raise HTTPException(status_code=409, detail="approval already resolved")
        events = await run_in_threadpool(store.run_events, requested.run_id)
        if (_snapshot(events) or {}).get("status") != "running":
            raise HTTPException(status_code=409, detail="run already finished")
        seq = await run_in_threadpool(
            store.append,
            run_id=requested.run_id,
            type="approval.resolved",
            actor="user",
            data={
                "approval_id": approval_id,
                "action": requested.data["action"],
                "reason": requested.data["reason"],
                "decision": body.decision,
            },
            trace_id=requested.trace_id,
            span_id=_new_span_id(),
            parent_span_id=requested.span_id,
        )
        return {"approval_id": approval_id, "decision": body.decision, "seq": seq}

    return app


async def _stream(store: EventStore, run_id: str, after: int) -> AsyncIterator[ServerSentEvent]:
    """Replay from `after`, then follow new events until run.finished.

    The id field is the seq, so a browser reconnect sends Last-Event-ID and
    resumes with no gap and no duplicate. The type is in the data, not the SSE
    event field, so one onmessage handler gets everything.
    """
    cursor = after
    while True:
        batch = await run_in_threadpool(store.read_after, run_id, cursor)
        for event in batch:
            cursor = event.seq
            yield ServerSentEvent(data=_event_json(event), id=str(event.seq))
            if event.type == "run.finished":
                return
        if not batch:
            await asyncio.sleep(POLL_SECONDS)


def main() -> None:
    import uvicorn

    uvicorn.run("apps.api.main:create_app", factory=True, host=HOST, port=PORT)


if __name__ == "__main__":
    main()
