"""The question endpoints: refused without a verdict, accepted, limited to two at once, stopped, read back.

The background job is replaced by a fake (no download, no model), so these tests stay offline.
"""

import json
import threading
import time

import pytest
from fastapi.testclient import TestClient

import apps.api.main as api_main
from apps.api.main import create_app
from core.events import EventStore
from core.qa.run import record

TRACE = "0123456789abcdef0123456789abcdef"
SPAN = "0123456789abcdef"
COMMIT = "b" * 40
REPO = {"source_url": "https://github.com/sangley97/example-skill", "kind": "skill"}
ORIGIN = {"Origin": "http://127.0.0.1:5173"}


@pytest.fixture
def runs_dir(tmp_path, monkeypatch):
    path = tmp_path / "runs"
    monkeypatch.setenv("SILVERNEEDLE_RUNS", str(path))
    return path


@pytest.fixture
def store(tmp_path):
    return EventStore(tmp_path / "events.sqlite3")


@pytest.fixture
def client(store, runs_dir):
    with TestClient(create_app(store, start=None)) as c:
        yield c


def _finished_run(store, with_verdict=True):
    run_id = "r" + "1" * 31
    store.append(run_id=run_id, type="run.created", actor="user",
                 data={"source_url": REPO["source_url"], "commit": None, "kind": "skill"},
                 trace_id=TRACE, span_id=SPAN)
    store.append(run_id=run_id, type="source.fetched", actor="workflow", trace_id=TRACE, span_id=SPAN,
                 data={"commit": COMMIT, "files": 1, "total_bytes": 10, "skills": [], "skills_total": 0})
    if with_verdict:
        store.append(run_id=run_id, type="finding.added", actor="scanner:skillspector", trace_id=TRACE, span_id=SPAN,
                     data={"scanner": "skillspector", "rule_id": "PE3", "severity": "HIGH", "kind": "credential_access",
                           "tier": "review", "file": "SKILL.md", "line": 3, "note": "PE3 (HIGH): đọc khoá. Đây là một lý do."})
        store.append(run_id=run_id, type="verdict.decided", actor="workflow", trace_id=TRACE, span_id=SPAN,
                     data={"label": "Cần xem kỹ", "scanned": [], "not_scanned": [], "errors": []})
    store.append(run_id=run_id, type="run.finished", actor="workflow", trace_id=TRACE, span_id=SPAN,
                 data={"status": "done", "reason": "hoàn tất"})
    return run_id


def _wait_for(client, run_id, qid, status, seconds=5.0):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        row = client.get(f"/api/runs/{run_id}/questions/{qid}").json()
        if row["status"] == status:
            return row
        time.sleep(0.02)
    raise AssertionError(f"question stayed at {row['status']}")


def _fake_job(monkeypatch, *, block=None):
    """Replace the background job. It records the result the way the real job does."""
    calls = []

    def fake(job, qa_dir, *, cancelled, **_):
        calls.append(job)
        if block is not None:
            block.wait(5)
        status = "stopped" if cancelled() else "done"
        row = {"qid": job.qid, "question": job.question, "created_at": job.created_at, "commit": job.commit,
               "label": job.label, "status": status, "reason": "fake", "answer": "", "points": [], "unknown": []}
        record(qa_dir, row)
        return row

    monkeypatch.setattr(api_main, "run_question", fake)
    return calls


def test_question_is_refused_for_a_run_without_a_verdict(client, store, runs_dir):
    run_id = _finished_run(store, with_verdict=False)
    r = client.post(f"/api/runs/{run_id}/questions", json={"question": "Skill này làm gì?"}, headers=ORIGIN)
    assert r.status_code == 409


def test_question_is_accepted_and_its_result_can_be_read_back(client, store, runs_dir, monkeypatch):
    _fake_job(monkeypatch)
    run_id = _finished_run(store)
    r = client.post(f"/api/runs/{run_id}/questions", json={"question": "Skill này làm gì?"}, headers=ORIGIN)
    assert r.status_code == 202, r.text
    qid = r.json()["qid"]
    row = _wait_for(client, run_id, qid, "done")
    assert row["question"] == "Skill này làm gì?" and row["commit"] == COMMIT and row["label"] == "Cần xem kỹ"
    assert [q["qid"] for q in client.get(f"/api/runs/{run_id}/questions").json()] == [qid]


def test_empty_or_long_question_is_refused_before_any_job(client, store, runs_dir, monkeypatch):
    calls = _fake_job(monkeypatch)
    run_id = _finished_run(store)
    for bad in ["", "   ", "a" * 301]:
        r = client.post(f"/api/runs/{run_id}/questions", json={"question": bad}, headers=ORIGIN)
        assert r.status_code == 422, bad
    assert calls == []


def test_a_third_question_at_once_is_refused_with_429(client, store, runs_dir, monkeypatch):
    gate = threading.Event()
    _fake_job(monkeypatch, block=gate)
    run_id = _finished_run(store)
    try:
        first = client.post(f"/api/runs/{run_id}/questions", json={"question": "một"}, headers=ORIGIN)
        second = client.post(f"/api/runs/{run_id}/questions", json={"question": "hai"}, headers=ORIGIN)
        third = client.post(f"/api/runs/{run_id}/questions", json={"question": "ba"}, headers=ORIGIN)
        assert first.status_code == 202 and second.status_code == 202
        assert third.status_code == 429
    finally:
        gate.set()
    _wait_for(client, run_id, first.json()["qid"], "done")
    _wait_for(client, run_id, second.json()["qid"], "done")
    # The slot comes back once the questions end.
    again = client.post(f"/api/runs/{run_id}/questions", json={"question": "bốn"}, headers=ORIGIN)
    assert again.status_code == 202


def test_stop_sets_the_flag_of_a_running_question(client, store, runs_dir, monkeypatch):
    gate = threading.Event()
    _fake_job(monkeypatch, block=gate)
    run_id = _finished_run(store)
    qid = client.post(f"/api/runs/{run_id}/questions", json={"question": "dừng"}, headers=ORIGIN).json()["qid"]
    stopped = client.post(f"/api/runs/{run_id}/questions/{qid}/stop", headers=ORIGIN)
    assert stopped.status_code == 200 and stopped.json()["changed"] is True
    gate.set()
    row = _wait_for(client, run_id, qid, "stopped")
    assert row["status"] == "stopped"
    # After it ended there is nothing to stop.
    again = client.post(f"/api/runs/{run_id}/questions/{qid}/stop", headers=ORIGIN)
    assert again.json()["changed"] is False


def test_question_from_another_site_is_refused(client, store, runs_dir, monkeypatch):
    _fake_job(monkeypatch)
    run_id = _finished_run(store)
    r = client.post(f"/api/runs/{run_id}/questions", json={"question": "x"}, headers={"Origin": "https://evil.example"})
    assert r.status_code == 403


def test_unknown_run_and_question_are_404(client, store, runs_dir):
    assert client.get("/api/runs/nope/questions").status_code == 200  # empty list, the run id is only checked by shape
    assert client.get("/api/runs/" + "r" * 31 + "/questions/" + "0" * 32).status_code == 404
    assert client.get("/api/runs/" + "r" * 31 + "/questions/not-hex").status_code == 404
