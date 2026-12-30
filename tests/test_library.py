"""GET /api/runs: the library rows come from the event log only, and survive a restart of the API."""

import json

import pytest
from fastapi.testclient import TestClient

from apps.api.main import create_app
from core.events import EventStore

TRACE = "0123456789abcdef0123456789abcdef"
SPAN = "0123456789abcdef"
URL = "https://github.com/sangley97/example-skill"
COMMIT_A = "a" * 40
COMMIT_B = "b" * 40
LABEL = "Chưa thấy vấn đề trong phần đã quét"


@pytest.fixture
def db_path(tmp_path):
    return tmp_path / "events.sqlite3"


@pytest.fixture
def store(db_path):
    return EventStore(db_path)


def _emit(store, run_id, type_, data, actor="workflow"):
    return store.append(run_id=run_id, type=type_, actor=actor, data=data, trace_id=TRACE, span_id=SPAN)


def _run(store, run_id, *, url=URL, kind="skill", commit=COMMIT_A, label=LABEL, finished=True, verdict=True,
         status="done"):
    """Write the events of one run the way the workflow does. Nothing here runs a check.
    The store allows nothing after run.finished except run.resumed, so the finish comes last."""
    _emit(store, run_id, "run.created", {"source_url": url, "commit": None, "kind": kind}, actor="user")
    _emit(store, run_id, "source.fetched", {"commit": commit, "files": 3, "total_bytes": 120})
    if verdict:
        _emit(store, run_id, "verdict.decided", {"label": label, "scanned": ["SKILL.md"], "not_scanned": [], "errors": []})
    if finished:
        _emit(store, run_id, "run.finished", {"status": status, "reason": "xong"})


def test_empty_log_gives_empty_list(store):
    with TestClient(create_app(store, start=None)) as c:
        r = c.get("/api/runs")
    assert r.status_code == 200
    assert r.json() == []


def test_lists_only_concluded_runs_with_the_fields_the_library_shows(store):
    _run(store, "r" * 32)
    with TestClient(create_app(store, start=None)) as c:
        rows = c.get("/api/runs").json()
    assert len(rows) == 1
    row = rows[0]
    assert set(row) == {"run_id", "source_url", "kind", "label", "commit", "checked_at"}
    assert row["run_id"] == "r" * 32
    assert row["source_url"] == URL
    assert row["kind"] == "skill"
    assert row["label"] == "NO_ISSUES_SEEN"
    assert row["commit"] == COMMIT_A
    assert row["checked_at"][:4].isdigit()


def test_runs_without_a_verdict_or_still_running_are_left_out(store):
    # No lifespan here (no `with`): starting the API would fail the "running" run as an orphan.
    _run(store, "1" * 32, url=URL + "-a", verdict=False)  # finished, no verdict
    _run(store, "2" * 32, url=URL + "-b", finished=False)  # no run.finished: still running
    _run(store, "3" * 32, url=URL + "-c")  # the only concluded one
    _emit(store, "4" * 32, "run.created", {"source_url": URL + "-d", "commit": None, "kind": "repo"}, actor="user")
    rows = TestClient(create_app(store, start=None)).get("/api/runs").json()
    assert [r["run_id"] for r in rows] == ["3" * 32]


def test_reopened_run_is_left_out_until_it_finishes_again(store):
    _run(store, "5" * 32, status="failed")
    _emit(store, "5" * 32, "run.resumed", {"from_step": "guide", "from_turn": None}, actor="user")
    # No lifespan (no `with`): a real start would fail the reopened run as an orphan and list it again.
    assert TestClient(create_app(store, start=None)).get("/api/runs").json() == []


def test_same_link_and_commit_shows_only_the_latest_run(store):
    _run(store, "a" * 32)
    _run(store, "b" * 32)  # same link and commit, later
    _run(store, "c" * 32, commit=COMMIT_B)  # same link, other commit: its own row
    with TestClient(create_app(store, start=None)) as c:
        rows = c.get("/api/runs").json()
    assert {(r["run_id"], r["commit"]) for r in rows} == {("b" * 32, COMMIT_A), ("c" * 32, COMMIT_B)}


def test_rows_are_newest_first(store):
    _run(store, "d" * 32, url=URL + "-old")
    _run(store, "e" * 32, url=URL + "-new")
    with TestClient(create_app(store, start=None)) as c:
        rows = c.get("/api/runs").json()
    assert [r["run_id"] for r in rows] == ["e" * 32, "d" * 32]


def test_unknown_label_text_is_left_out(store):
    _run(store, "f" * 32, label="nhãn lạ")
    with TestClient(create_app(store, start=None)) as c:
        assert c.get("/api/runs").json() == []


def test_listing_writes_nothing(store):
    _run(store, "9" * 32)
    before = store.last_seq("9" * 32)
    total_before = len(store.library_events()["9" * 32])
    with TestClient(create_app(store, start=None)) as c:
        c.get("/api/runs")
    assert store.last_seq("9" * 32) == before
    assert len(store.library_events()["9" * 32]) == total_before


def test_library_events_keep_only_the_types_the_rows_need(store):
    _emit(store, "7" * 32, "run.created", {"source_url": URL, "commit": None, "kind": "skill"}, actor="user")
    _emit(store, "7" * 32, "step.started", {"step": "scan"})
    _emit(store, "7" * 32, "source.fetched", {"commit": COMMIT_A, "files": 1, "total_bytes": 1})
    _emit(store, "7" * 32, "verdict.decided", {"label": LABEL, "scanned": [], "not_scanned": [], "errors": []})
    _emit(store, "7" * 32, "run.finished", {"status": "done", "reason": "xong"})
    grouped = store.library_events()["7" * 32]
    assert {e.type for e in grouped} == {"run.created", "source.fetched", "verdict.decided", "run.finished"}


def test_restart_keeps_old_results_readable(db_path, tmp_path, monkeypatch):
    """Stop the API, start it again on the same database: the library row, the result, the events and the
    guide of an old run are all still there. Nothing is re-run."""
    monkeypatch.setenv("SILVERNEEDLE_RUNS", str(tmp_path / "runs"))
    run_id = "c0ffee" + "0" * 26
    store = EventStore(db_path)
    _run(store, run_id)
    guide_dir = tmp_path / "runs" / run_id / "guide"
    guide_dir.mkdir(parents=True)
    (guide_dir / "result.json").write_text(json.dumps({"status": "ok", "marker": "hướng dẫn cũ"}), encoding="utf-8")
    store_events = store.run_events(run_id)

    # first "process"
    with TestClient(create_app(store, start=None)) as c:
        assert c.get("/api/runs").json()[0]["run_id"] == run_id
    # second "process": a fresh store and app on the same file
    restarted = EventStore(db_path)
    with TestClient(create_app(restarted, start=None)) as c:
        rows = c.get("/api/runs").json()
        assert [r["run_id"] for r in rows] == [run_id]
        assert rows[0]["label"] == "NO_ISSUES_SEEN"
        snap = c.get(f"/api/runs/{run_id}").json()
        assert snap["status"] == "done"
        guide = c.get(f"/api/runs/{run_id}/guide").json()
        assert guide["marker"] == "hướng dẫn cũ"
        stream = c.get(f"/api/runs/{run_id}/events?after=0").text
        assert stream.count("data: ") == len(store_events)
        assert c.get(f"/api/runs/{run_id}/questions").json() == []
