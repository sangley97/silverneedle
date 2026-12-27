import json
import socket
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest
import uvicorn
from fastapi.testclient import TestClient

from apps.api.main import create_app
from core.events import EventStore

TRACE = "0123456789abcdef0123456789abcdef"
SPAN = "0123456789abcdef"
REPO = {"source_url": "https://github.com/sangley97/example-skill", "kind": "skill"}


@pytest.fixture
def store(tmp_path):
    return EventStore(tmp_path / "events.sqlite3")


@pytest.fixture
def client(store):
    with TestClient(create_app(store, start=None)) as c:
        yield c


def _new_run(client):
    r = client.post("/api/runs", json=REPO)
    assert r.status_code == 201, r.text
    return r.json()


def _add_steps(store, run_id, n, start=0):
    for i in range(start, start + n):
        store.append(run_id=run_id, type="step.started", actor="workflow",
                     data={"step": f"s{i}"}, trace_id=TRACE, span_id=SPAN)


def _read_sse(response, limit=None):
    """Parse SSE frames into dicts with id and data. Stops after `limit` events."""
    out = []
    frame = {}
    for line in response.iter_lines():
        if line == "":
            if "data" in frame:
                out.append({"id": int(frame["id"]), "event": json.loads(frame["data"])})
                if limit is not None and len(out) >= limit:
                    break
            frame = {}
            continue
        if line.startswith(":"):
            continue
        key, _, value = line.partition(": ")
        frame[key] = value
    return out


def test_create_run_writes_run_created(client, store):
    body = _new_run(client)
    assert len(body["run_id"]) == 32 and len(body["trace_id"]) == 32
    events = store.run_events(body["run_id"])
    assert [e.type for e in events] == ["run.created"]
    assert events[0].trace_id == body["trace_id"]
    assert events[0].data["kind"] == "skill"


@pytest.mark.parametrize("url", [
    "http://github.com/a/b",
    "https://example.com/a/b",
    "https://github.com/a/b c",
    "https://github.com/",
])
def test_create_run_rejects_non_github_urls(client, url):
    r = client.post("/api/runs", json={"source_url": url, "kind": "repo"})
    assert r.status_code == 422


def test_create_run_rejects_unknown_kind(client):
    r = client.post("/api/runs", json={"source_url": REPO["source_url"], "kind": "app"})
    assert r.status_code == 422


def test_snapshot_shows_status_and_last_seq(client, store):
    run = _new_run(client)
    snap = client.get(f"/api/runs/{run['run_id']}").json()
    assert snap["status"] == "running"
    assert snap["last_seq"] == run["last_seq"]
    assert snap["source_url"] == REPO["source_url"]
    _add_steps(store, run["run_id"], 2)
    assert client.get(f"/api/runs/{run['run_id']}").json()["last_seq"] == run["last_seq"] + 2


def test_unknown_run_is_404(client):
    assert client.get("/api/runs/nope").status_code == 404
    assert client.get("/api/runs/nope/events").status_code == 404
    assert client.post("/api/runs/nope/stop").status_code == 404


def test_stream_replays_all_and_closes_on_run_finished(client, store):
    run = _new_run(client)
    rid = run["run_id"]
    _add_steps(store, rid, 3)
    store.append(run_id=rid, type="run.finished", actor="workflow",
                 data={"status": "done", "reason": "ok"}, trace_id=TRACE, span_id=SPAN)
    with client.stream("GET", f"/api/runs/{rid}/events") as r:
        assert r.headers["content-type"].startswith("text/event-stream")
        events = _read_sse(r)
    assert [e["id"] for e in events] == [1, 2, 3, 4, 5]
    assert events[-1]["event"]["type"] == "run.finished"
    assert events[0]["event"]["type"] == "run.created"
    assert events[1]["event"]["data"] == {"step": "s0"}
    assert client.get(f"/api/runs/{rid}").json()["status"] == "done"


def test_disconnect_after_5th_event_and_reconnect_gives_no_gap_no_duplicate(client, store):
    run = _new_run(client)
    rid = run["run_id"]
    _add_steps(store, rid, 9)  # 10 events in total
    store.append(run_id=rid, type="run.finished", actor="workflow",
                 data={"status": "done", "reason": "ok"}, trace_id=TRACE, span_id=SPAN)  # 11th

    with client.stream("GET", f"/api/runs/{rid}/events") as first:
        head = _read_sse(first, limit=5)
    assert [e["id"] for e in head] == [1, 2, 3, 4, 5]

    # Browser reconnect: sends Last-Event-ID with the last seq it got.
    with client.stream("GET", f"/api/runs/{rid}/events",
                       headers={"Last-Event-ID": str(head[-1]["id"])}) as second:
        tail = _read_sse(second)
    ids = [e["id"] for e in head] + [e["id"] for e in tail]
    assert ids == list(range(1, 12))
    assert len(set(ids)) == len(ids)


def test_last_event_id_wins_over_after(client, store):
    run = _new_run(client)
    rid = run["run_id"]
    _add_steps(store, rid, 3)
    store.append(run_id=rid, type="run.finished", actor="workflow",
                 data={"status": "done", "reason": "ok"}, trace_id=TRACE, span_id=SPAN)
    with client.stream("GET", f"/api/runs/{rid}/events?after=4",
                       headers={"Last-Event-ID": "2"}) as r:
        events = _read_sse(r)
    assert [e["id"] for e in events] == [3, 4, 5]  # created=1, steps=2..4, finished=5


def test_after_query_is_used_without_header(client, store):
    run = _new_run(client)
    rid = run["run_id"]
    _add_steps(store, rid, 2)
    store.append(run_id=rid, type="run.finished", actor="workflow",
                 data={"status": "failed", "reason": "boom"}, trace_id=TRACE, span_id=SPAN)
    with client.stream("GET", f"/api/runs/{rid}/events?after=2") as r:
        assert [e["id"] for e in _read_sse(r)] == [3, 4]


def test_bad_last_event_id_is_400(client):
    run = _new_run(client)
    r = client.get(f"/api/runs/{run['run_id']}/events", headers={"Last-Event-ID": "abc"})
    assert r.status_code == 400


def test_live_events_are_followed_until_finish(client, store):
    run = _new_run(client)
    rid = run["run_id"]

    def writer():
        time.sleep(0.3)
        _add_steps(store, rid, 2)
        time.sleep(0.3)
        store.append(run_id=rid, type="run.finished", actor="workflow",
                     data={"status": "done", "reason": "ok"}, trace_id=TRACE, span_id=SPAN)

    t = threading.Thread(target=writer)
    t.start()
    with client.stream("GET", f"/api/runs/{rid}/events") as r:
        events = _read_sse(r)
    t.join()
    assert [e["id"] for e in events] == [1, 2, 3, 4]


def test_stop_marks_run_stopped_once(client, store):
    run = _new_run(client)
    rid = run["run_id"]
    r1 = client.post(f"/api/runs/{rid}/stop")
    assert r1.json()["changed"] is True
    assert client.get(f"/api/runs/{rid}").json()["status"] == "stopped"
    r2 = client.post(f"/api/runs/{rid}/stop")
    assert r2.json() == {"run_id": rid, "status": "stopped", "changed": False, "seq": None}
    finished = [e for e in store.run_events(rid) if e.type == "run.finished"]
    assert len(finished) == 1 and finished[0].data["status"] == "stopped"


def test_approval_resolution_and_pending_list(client, store):
    run = _new_run(client)
    rid = run["run_id"]
    store.append(run_id=rid, type="approval.requested", actor="agent:investigator",
                 data={"approval_id": "ap1", "action": "delete_file", "reason": "clean up"},
                 trace_id=TRACE, span_id=SPAN)
    snap = client.get(f"/api/runs/{rid}").json()
    assert snap["pending_approvals"] == [{"approval_id": "ap1", "action": "delete_file", "reason": "clean up"}]

    r = client.post("/api/approvals/ap1", json={"decision": "deny"})
    assert r.status_code == 200 and r.json()["decision"] == "deny"
    assert client.get(f"/api/runs/{rid}").json()["pending_approvals"] == []

    again = client.post("/api/approvals/ap1", json={"decision": "approve"})
    assert again.status_code == 409


def test_approval_unknown_is_404_and_bad_decision_422(client, store):
    assert client.post("/api/approvals/none", json={"decision": "approve"}).status_code == 404
    run = _new_run(client)
    store.append(run_id=run["run_id"], type="approval.requested", actor="agent:investigator",
                 data={"approval_id": "ap2", "action": "x", "reason": "y"}, trace_id=TRACE, span_id=SPAN)
    assert client.post("/api/approvals/ap2", json={"decision": "maybe"}).status_code == 422


def test_approval_after_run_finished_is_409(client, store):
    run = _new_run(client)
    rid = run["run_id"]
    store.append(run_id=rid, type="approval.requested", actor="agent:investigator",
                 data={"approval_id": "ap3", "action": "x", "reason": "y"}, trace_id=TRACE, span_id=SPAN)
    client.post(f"/api/runs/{rid}/stop")
    assert client.post("/api/approvals/ap3", json={"decision": "approve"}).status_code == 409


def test_post_from_foreign_origin_is_refused(client):
    r = client.post("/api/runs", json=REPO, headers={"Origin": "https://evil.example"})
    assert r.status_code == 403
    r = client.post("/api/runs", json=REPO, headers={"Origin": "http://localhost:5173"})
    assert r.status_code == 201
    r = client.post("/api/runs", json=REPO, headers={"Origin": "http://127.0.0.1:8765"})
    assert r.status_code == 201


def test_get_is_not_origin_checked(client):
    run = _new_run(client)
    assert client.get(f"/api/runs/{run['run_id']}", headers={"Origin": "https://evil.example"}).status_code == 200


@pytest.fixture
def live(tmp_path):
    """A real uvicorn server on a free port, so concurrent requests really overlap."""
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    store = EventStore(tmp_path / "live.sqlite3")
    server = uvicorn.Server(uvicorn.Config(create_app(store, start=None), host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    while not server.started:
        time.sleep(0.01)
    yield f"http://127.0.0.1:{port}", store
    server.should_exit = True
    thread.join(timeout=10)


def test_concurrent_approvals_and_stops_write_exactly_once(live):
    base, store = live
    with httpx.Client(base_url=base) as setup:
        # 20 trials of 6 simultaneous approve/deny calls on one approval.
        for trial in range(20):
            rid = setup.post("/api/runs", json=REPO).json()["run_id"]
            store.append(run_id=rid, type="approval.requested", actor="agent:investigator",
                         data={"approval_id": f"ap{trial}", "action": "write", "reason": "x"},
                         trace_id=TRACE, span_id=SPAN)
            barrier = threading.Barrier(6)

            def decide(decision, trial=trial, barrier=barrier):
                with httpx.Client(base_url=base) as c:
                    barrier.wait()
                    return c.post(f"/api/approvals/ap{trial}", json={"decision": decision}).status_code

            with ThreadPoolExecutor(max_workers=6) as pool:
                codes = list(pool.map(decide, ["approve", "deny"] * 3))
            assert sorted(codes) == [200] + [409] * 5, codes
            resolved = [e for e in store.run_events(rid) if e.type == "approval.resolved"]
            assert len(resolved) == 1

        # 20 trials of 2 simultaneous stops on one running run.
        for _ in range(20):
            rid = setup.post("/api/runs", json=REPO).json()["run_id"]
            barrier = threading.Barrier(2)

            def stop(_, barrier=barrier, rid=rid):
                with httpx.Client(base_url=base) as c:
                    barrier.wait()
                    return c.post(f"/api/runs/{rid}/stop").json()["changed"]

            with ThreadPoolExecutor(max_workers=2) as pool:
                changed = list(pool.map(stop, [0, 1]))
            assert sorted(changed) == [False, True], changed
            finished = [e for e in store.run_events(rid) if e.type == "run.finished"]
            assert len(finished) == 1


def test_stream_of_reopened_run_closes_only_at_the_new_finish(client, store):
    run = _new_run(client)
    rid = run["run_id"]
    _add_steps(store, rid, 1)
    store.append(run_id=rid, type="run.finished", actor="workflow",
                 data={"status": "failed", "reason": "boom"}, trace_id=TRACE, span_id=SPAN)
    store.append(run_id=rid, type="run.resumed", actor="workflow",
                 data={"from_step": "s0", "from_turn": None}, trace_id=TRACE, span_id=SPAN)
    _add_steps(store, rid, 1, start=1)
    store.append(run_id=rid, type="run.finished", actor="workflow",
                 data={"status": "done", "reason": "ok"}, trace_id=TRACE, span_id=SPAN)
    with client.stream("GET", f"/api/runs/{rid}/events") as r:
        events = _read_sse(r)
    # Replay passes the old run.finished (seq 3) and keeps going; closes at seq 6.
    assert [e["id"] for e in events] == [1, 2, 3, 4, 5, 6]
    assert client.get(f"/api/runs/{rid}").json()["status"] == "done"


def test_after_last_seq_on_finished_run_closes_at_once(client, store):
    run = _new_run(client)
    rid = run["run_id"]
    store.append(run_id=rid, type="run.finished", actor="workflow",
                 data={"status": "done", "reason": "ok"}, trace_id=TRACE, span_id=SPAN)
    with client.stream("GET", f"/api/runs/{rid}/events?after=2") as r:
        assert _read_sse(r) == []


@pytest.mark.parametrize("query, headers", [
    ("after=9223372036854775808", {}),
    ("", {"Last-Event-ID": "99999999999999999999"}),
    ("", {"Last-Event-ID": "1_000"}),
    ("", {"Last-Event-ID": "-3"}),
])
def test_oversized_or_malformed_cursors_are_400(client, query, headers):
    rid = _new_run(client)["run_id"]
    r = client.get(f"/api/runs/{rid}/events?{query}", headers=headers)
    assert r.status_code in (400, 422)


def test_health_identifies_silverneedle(tmp_path):
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from apps.api.main import create_app

    from core.events import EventStore

    client = TestClient(create_app(store=EventStore(tmp_path / "h.sqlite3"), start=None))
    body = client.get("/api/health").json()
    assert body["app"] == "silverneedle"
