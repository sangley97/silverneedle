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
import shutil
import socket
import sys
import threading
import uuid
from contextlib import asynccontextmanager
from collections.abc import AsyncIterator, Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlsplit

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse
from fastapi.sse import EventSourceResponse, ServerSentEvent
from pydantic import BaseModel, Field, field_validator
from starlette.concurrency import run_in_threadpool

from core.events import Event, EventError, EventStore
from core.harness.claude_cli import DEFAULT_MODEL, ClaudeCli
from core.harness.runstore import write_json_atomic
from core.harness.loop import PermissionDenied
from core.memory import proposal as proposals
from core.memory.chat import memory_for_answer, remember_request
from core.memory.store import MemoryRefused, MemoryStore, StoreBusy, StoreCorrupt, check_key
from core.events.store import MAX_SEQ, ConflictError, NotFoundError
from core.qa.run import (
    QaJob,
    QuestionError,
    mark_orphan_questions,
    normalize_question,
    queued_row,
    read_result,
    record,
    run_question,
)
from core.qa.run import QUESTION_MAX_CHARS
from core.verdict import Label
from core.workflow.check import RunRef, run_check
from core.workflow.fetch import parse_github_url, remove_tree
from core.workflow.resume import History, SavedState, StateUnusable, current_events, interrupted

HOST = "127.0.0.1"
PORT = int(os.environ.get("SILVERNEEDLE_PORT", "8765"))
DEFAULT_DB = "runs/events.sqlite3"
DEFAULT_RUNS_DIR = "runs"
DEFAULT_MEMORY_DIR = "memory"
MEMORY_COOKIE = "sn_user"
MEMORY_COOKIE_MAX_AGE = 365 * 24 * 3600
_MEMORY_USER_RE = re.compile(r"u[0-9a-f]{32}")
POLL_SECONDS = 0.5
_LOCAL_HOSTS = {"127.0.0.1", "localhost"}
_SEQ_RE = re.compile(r"^[0-9]{1,19}$")
_RUN_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_QID_RE = re.compile(r"^[0-9a-f]{32}$")
# Questions answered at the same time, across all runs. A third question is refused until one ends.
QUESTIONS_AT_ONCE = 2
QA_REASON_LINES = 8
QA_REASON_CHARS = 200


ORPHAN_REASON = "API khởi động lại khi lượt đang chạy"
ORPHAN_QUESTION_REASON = "API khởi động lại khi câu hỏi đang chạy"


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


class QuestionCreate(BaseModel):
    question: str = Field(min_length=1, max_length=QUESTION_MAX_CHARS)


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


def _memory_root() -> Path:
    return Path(os.environ.get("SILVERNEEDLE_MEMORY", DEFAULT_MEMORY_DIR))


def _memory_user(request: Request, response: Response) -> str:
    """The memory owner for this browser. There is no login: the server issues a random id in an HttpOnly cookie.

    The id is never read from the body or the query string. A missing or malformed cookie gets a new id.
    """
    current = request.cookies.get(MEMORY_COOKIE)
    if current is not None and _MEMORY_USER_RE.fullmatch(current):
        return current
    user_id = "u" + secrets.token_hex(16)
    response.set_cookie(MEMORY_COOKIE, user_id, max_age=MEMORY_COOKIE_MAX_AGE, httponly=True,
                        samesite="lax", path="/")
    return user_id


def _cookie_user(request: Request) -> str | None:
    """The memory owner named by the cookie, or None. Never issues a new id."""
    current = request.cookies.get(MEMORY_COOKIE)
    return current if current is not None and _MEMORY_USER_RE.fullmatch(current) else None


def _memory_for_question(job: QaJob, qa_dir: Path, memory_root: Path, user_id: str) -> str:
    """Propose what the question asks to keep, then read the memory for the answer. Runs on the question's thread.

    Nothing is written to the memory here: a proposal waits for the person's approval."""
    store = MemoryStore(memory_root, user_id)
    model = ClaudeCli(model=DEFAULT_MODEL) if shutil.which("claude") is not None else None
    proposal = None
    try:
        saved, proposal = remember_request(store, job.question, job.qid, model)
        context = memory_for_answer(store)
    except (MemoryRefused, StoreBusy, StoreCorrupt, OSError) as exc:
        saved, context = f"refused: {type(exc).__name__}", ""
    # A separate file: result.json belongs to the question's own result. Holds no memory text.
    write_json_atomic(qa_dir / "memory.json", {"memory_saved": saved, "memory_lines_read": len(context.splitlines())})
    if proposal is not None:
        proposals.save(qa_dir, user_id, proposal)
    return context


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


def _resume_facts(events: list[Event], run_dir: Path) -> dict[str, Any]:
    """Whether the app cut this run off, and if so whether it can be continued."""
    if not interrupted(events):
        return {"interrupted": False, "resumable": False, "resume_blocked": None}
    try:
        SavedState.load(run_dir)
    except StateUnusable as exc:
        return {"interrupted": True, "resumable": False, "resume_blocked": str(exc)}
    return {"interrupted": True, "resumable": True, "resume_blocked": None}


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
    """Runs still "running" when this API starts have no worker: fail them and delete their leftover source.
    Questions still queued or running have no worker either: they are marked failed too."""
    for run_id in store.fail_orphaned_runs(ORPHAN_REASON):
        remove_tree(runs_dir / run_id / "source")
    mark_orphan_questions(runs_dir, ORPHAN_QUESTION_REASON)
    # A proposal outlives a restart; only those older than a day are dropped.
    proposals.expire_all(runs_dir, _memory_root())


def _label_facts(events: list[Event]) -> tuple[str, str, tuple[str, ...]]:
    """The label, its key and the reasons code wrote for it. Taken from the event log only; no model."""
    verdict = next(e for e in reversed(events) if e.type == "verdict.decided")
    label_text = verdict.data["label"]
    key = Label(label_text).name
    if key == "INSUFFICIENT":
        raw = list(verdict.data["errors"]) + list(verdict.data["not_scanned"])
    elif key == "NO_ISSUES_SEEN":
        raw = []
    else:
        raw = [e.data["note"] for e in current_events(events)
               if e.type == "finding.added" and e.data["tier"] in ("block", "review")]
    reasons = [r[:QA_REASON_CHARS] for r in raw if r][:QA_REASON_LINES]
    return label_text, key, tuple(reasons)


def _library_rows(grouped: dict[str, list[Event]]) -> list[dict[str, Any]]:
    """One row per (link, commit): the latest run that has a verdict. Runs still going, runs with no verdict
    and runs with no scanned commit are left out. Only the event log is read; nothing is written."""
    latest: dict[tuple[str, str], tuple[int, dict[str, Any]]] = {}
    for run_id, events in grouped.items():
        snap = _snapshot(events)
        if snap is None or snap["status"] == "running" or not snap["commit"]:
            continue
        verdicts = [e for e in events if e.type == "verdict.decided"]
        if not verdicts:
            continue
        verdict = verdicts[-1]
        try:
            label = Label(verdict.data["label"]).name
        except ValueError:
            continue
        key = (snap["source_url"], snap["commit"])
        if key in latest and latest[key][0] > verdict.seq:
            continue
        latest[key] = (verdict.seq, {
            "run_id": run_id,
            "source_url": snap["source_url"],
            "kind": snap["kind"],
            "label": label,
            "commit": snap["commit"],
            "checked_at": verdict.ts,
        })
    return [row for _, row in sorted(latest.values(), key=lambda item: item[0], reverse=True)]


def _memory_note(qa_dir: Path) -> dict[str, Any] | None:
    """What happened to the memory of one question: the save outcome and the number of lines read. No memory text."""
    try:
        side = json.loads((qa_dir / "memory.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    saved = side.get("memory_saved") if isinstance(side, dict) else None
    lines = side.get("memory_lines_read") if isinstance(side, dict) else None
    if not isinstance(saved, str) or not isinstance(lines, int):
        return None
    return {"saved": saved, "lines_read": lines}


def _proposal_note(qa_dir: Path, note: dict[str, Any], user_id: str | None) -> None:
    """Add where the proposal stands. Its key and text go only to the browser that asked, while it is pending."""
    state, proposal = proposals.view(qa_dir, _memory_root(), user_id)
    if not state:
        return
    note["saved"] = "proposed" if state == proposals.PENDING else state
    if proposal is None:
        return
    try:
        replaces = bool(MemoryStore(_memory_root(), user_id).read(proposal.key))
    except (MemoryRefused, StoreBusy, StoreCorrupt, OSError):
        replaces = False
    note["proposal"] = {"key": proposal.key, "text": proposal.text, "replaces": replaces}


def _question_row(qa_dir: Path, user_id: str | None = None) -> dict[str, Any]:
    """The result of one question, with its memory note when it has one. The result file itself is not changed."""
    row = read_result(qa_dir / "result.json")
    note = _memory_note(qa_dir)
    if note is not None:
        _proposal_note(qa_dir, note, user_id)
        row["memory"] = note
    return row


def _question_rows(runs_dir: Path, run_id: str, user_id: str | None = None) -> list[dict[str, Any]]:
    rows = []
    for path in (runs_dir / run_id / "qa").glob("*/result.json"):
        try:
            rows.append(_question_row(path.parent, user_id))
        except (OSError, ValueError):
            continue
    return sorted(rows, key=lambda r: (r.get("created_at", ""), r.get("qid", "")))


def _run_question_thread(job: QaJob, qa_dir: Path, stop: threading.Event, slots: threading.BoundedSemaphore,
                         stops: dict[str, threading.Event], lock: threading.Lock,
                         memory_root: Path, user_id: str) -> None:
    try:
        try:
            memory = _memory_for_question(job, qa_dir, memory_root, user_id)
        except Exception:  # memory is optional: the question is still answered, without it
            memory = ""
        run_question(job, qa_dir, cancelled=stop.is_set, memory=memory)
    finally:
        with lock:
            stops.pop(job.qid, None)
        slots.release()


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
    app.state.qa_slots = threading.BoundedSemaphore(QUESTIONS_AT_ONCE)
    app.state.qa_stops: dict[str, threading.Event] = {}  # qid -> stop flag, while the question runs
    app.state.qa_lock = threading.Lock()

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

    @app.get("/api/runs")
    async def list_runs(store: EventStore = Depends(get_store)) -> list[dict[str, Any]]:
        """The library: the latest concluded run of each link and commit, newest first. Read-only."""
        grouped = await run_in_threadpool(store.library_events)
        return _library_rows(grouped)

    @app.get("/api/runs/{run_id}")
    async def get_run(run_id: str, store: EventStore = Depends(get_store)) -> dict[str, Any]:
        events = await run_in_threadpool(store.run_events, run_id)
        snap = _snapshot(events)
        if snap is None:
            raise HTTPException(status_code=404, detail="run not found")
        if _RUN_ID_RE.fullmatch(run_id):
            snap.update(await run_in_threadpool(_resume_facts, events, _runs_dir() / run_id))
        return snap

    @app.post("/api/runs/{run_id}/resume", status_code=202, dependencies=[Depends(check_origin)])
    async def resume_run(run_id: str, store: EventStore = Depends(get_store)) -> dict[str, Any]:
        """Continue a run that was cut off when the app closed, on the same commit."""
        if not _RUN_ID_RE.fullmatch(run_id):
            raise HTTPException(status_code=404, detail="run not found")
        events = await run_in_threadpool(store.run_events, run_id)
        snap = _snapshot(events)
        if snap is None:
            raise HTTPException(status_code=404, detail="run not found")
        facts = await run_in_threadpool(_resume_facts, events, _runs_dir() / run_id)
        if not facts["resumable"]:
            raise HTTPException(status_code=409, detail=facts["resume_blocked"] or "lượt này không phải lượt bị ngắt")
        trace_id = events[0].trace_id
        # The store takes one run.resumed per ended run, so a second press gets 409 (ConflictError).
        seq = await run_in_threadpool(
            store.append, run_id=run_id, type="run.resumed", actor="user",
            data={"from_step": History.from_events(events).from_step, "from_turn": None},
            trace_id=trace_id, span_id=_new_span_id(),
        )
        if start is not None:
            start(store, RunRef(run_id=run_id, trace_id=trace_id, source_url=snap["source_url"], kind=snap["kind"]))
        return {"run_id": run_id, "last_seq": seq}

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

    @app.post("/api/runs/{run_id}/questions", status_code=202, dependencies=[Depends(check_origin)])
    async def ask_question(run_id: str, body: QuestionCreate, request: Request, response: Response,
                           store: EventStore = Depends(get_store)) -> dict[str, Any]:
        """Start one question about a finished run. Answered in the background; poll the question for its result."""
        if not _RUN_ID_RE.fullmatch(run_id):
            raise HTTPException(status_code=404, detail="run not found")
        events = await run_in_threadpool(store.run_events, run_id)
        snap = _snapshot(events)
        if snap is None:
            raise HTTPException(status_code=404, detail="run not found")
        if snap["status"] == "running":
            raise HTTPException(status_code=409, detail="lượt này còn đang chạy; hỏi sau khi lượt xong")
        if not any(e.type == "verdict.decided" for e in events) or not snap["commit"]:
            raise HTTPException(status_code=409, detail="lượt này chưa có kết luận, nên chưa hỏi được")
        try:
            question = normalize_question(body.question)
        except QuestionError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        if not app.state.qa_slots.acquire(blocking=False):
            raise HTTPException(status_code=429, detail=f"đang có {QUESTIONS_AT_ONCE} câu hỏi chạy, thử lại sau")
        try:
            label, key, reasons = _label_facts(events)
            job = QaJob(qid=uuid.uuid4().hex, question=question, source_url=snap["source_url"], commit=snap["commit"],
                        label=label, label_key=key, reasons=reasons,
                        created_at=datetime.now(timezone.utc).isoformat(timespec="seconds"))
            qa_dir = _runs_dir() / run_id / "qa" / job.qid
            row = queued_row(job)
            await run_in_threadpool(record, qa_dir, row)
            stop = threading.Event()
            with app.state.qa_lock:
                app.state.qa_stops[job.qid] = stop
            user_id = _memory_user(request, response)
            threading.Thread(
                target=_run_question_thread,
                args=(job, qa_dir, stop, app.state.qa_slots, app.state.qa_stops, app.state.qa_lock,
                      _memory_root(), user_id),
                name=f"qa-{job.qid}",
                daemon=True,
            ).start()
        except BaseException:
            app.state.qa_slots.release()
            raise
        return row

    @app.get("/api/memory")
    async def list_memory(request: Request, response: Response) -> dict[str, Any]:
        """What is remembered for this browser. Each entry has its source and its created and updated dates."""
        user_id = _memory_user(request, response)
        try:
            entries = await run_in_threadpool(lambda: MemoryStore(_memory_root(), user_id).read())
        except (StoreBusy, StoreCorrupt) as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        return {"entries": [e.__dict__ for e in entries]}

    @app.delete("/api/memory/{key}", status_code=204, dependencies=[Depends(check_origin)])
    async def delete_memory(key: str, request: Request, response: Response) -> Response:
        """Remove one remembered entry of this browser. Other browsers' entries are not reachable from here."""
        user_id = _memory_user(request, response)
        try:
            check_key(key)
            removed = await run_in_threadpool(lambda: MemoryStore(_memory_root(), user_id).delete(key))
        except MemoryRefused as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except (StoreBusy, StoreCorrupt) as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        if not removed:
            raise HTTPException(status_code=404, detail="không có mục này")
        return Response(status_code=204)

    @app.get("/api/runs/{run_id}/questions")
    async def list_questions(run_id: str, request: Request) -> list[dict[str, Any]]:
        if not _RUN_ID_RE.fullmatch(run_id):
            raise HTTPException(status_code=404, detail="run not found")
        return await run_in_threadpool(_question_rows, _runs_dir(), run_id, _cookie_user(request))

    @app.get("/api/runs/{run_id}/questions/{qid}")
    async def get_question(run_id: str, qid: str, request: Request) -> dict[str, Any]:
        if not (_RUN_ID_RE.fullmatch(run_id) and _QID_RE.fullmatch(qid)):
            raise HTTPException(status_code=404, detail="question not found")
        qa_dir = _runs_dir() / run_id / "qa" / qid
        try:
            return _question_row(qa_dir, _cookie_user(request))
        except (OSError, ValueError) as exc:
            raise HTTPException(status_code=404, detail="question not found") from exc

    @app.post("/api/runs/{run_id}/questions/{qid}/memory", dependencies=[Depends(check_origin)])
    async def decide_memory(run_id: str, qid: str, body: ApprovalDecision, request: Request) -> dict[str, Any]:
        """Approve or reject what a question asked to remember. Only the decision is read from the request:
        what is written is the proposal saved on this machine."""
        if not (_RUN_ID_RE.fullmatch(run_id) and _QID_RE.fullmatch(qid)):
            raise HTTPException(status_code=404, detail="question not found")
        user_id = _cookie_user(request)
        if user_id is None:
            raise HTTPException(status_code=403, detail="chỉ người đã hỏi mới duyệt được")
        qa_dir = _runs_dir() / run_id / "qa" / qid
        try:
            outcome = await run_in_threadpool(proposals.decide, qa_dir, _memory_root(), user_id, body.decision)
        except proposals.NoProposal as exc:
            raise HTTPException(status_code=404, detail="câu hỏi này không có đề xuất ghi nhớ") from exc
        except proposals.NotOwner as exc:
            raise HTTPException(status_code=403, detail="chỉ người đã hỏi mới duyệt được") from exc
        except proposals.AlreadyDecided as exc:
            raise HTTPException(status_code=409, detail="đề xuất này đã được quyết") from exc
        except proposals.ProposalExpired as exc:
            raise HTTPException(status_code=410, detail="đề xuất đã quá 24 giờ nên đã bỏ") from exc
        except (MemoryRefused, PermissionDenied) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except (StoreBusy, StoreCorrupt) as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        return {"qid": qid, "decision": body.decision, "outcome": outcome}

    @app.post("/api/runs/{run_id}/questions/{qid}/stop", dependencies=[Depends(check_origin)])
    async def stop_question(run_id: str, qid: str) -> dict[str, Any]:
        if not (_RUN_ID_RE.fullmatch(run_id) and _QID_RE.fullmatch(qid)):
            raise HTTPException(status_code=404, detail="question not found")
        with app.state.qa_lock:
            stop = app.state.qa_stops.get(qid)
            if stop is not None:
                stop.set()
        if stop is None:
            path = _runs_dir() / run_id / "qa" / qid / "result.json"
            if not path.is_file():
                raise HTTPException(status_code=404, detail="question not found")
            return {"qid": qid, "changed": False}
        return {"qid": qid, "changed": True}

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
