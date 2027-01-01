import sqlite3

import pytest
from pydantic import BaseModel

from core.events import EventError, EventStore
from core.events.models import EVENT_MODELS, FindingAdded, RunCreated

TRACE = "0123456789abcdef0123456789abcdef"
SPAN = "0123456789abcdef"


@pytest.fixture
def store(tmp_path):
    return EventStore(tmp_path / "events.sqlite3")


def _append(store, run_id="r1", type="run.created", data=None, actor="user", **kw):
    if data is None:
        data = {"source_url": "https://github.com/a/b", "commit": None, "kind": "skill"}
    return store.append(
        run_id=run_id, type=type, actor=actor, data=data, trace_id=TRACE, span_id=SPAN, **kw
    )


def test_append_and_read_back_in_order(store):
    s1 = _append(store)
    s2 = _append(store, type="step.started", data={"step": "fetch"}, actor="workflow")
    events = store.read_after("r1", 0)
    assert [e.seq for e in events] == [s1, s2]
    assert events[1].type == "step.started"
    assert events[1].data == {"step": "fetch"}
    assert events[0].schema_version == 1
    assert events[0].ts.endswith("+00:00")


def test_read_after_returns_only_newer_events(store):
    seqs = [_append(store, type="step.started", data={"step": f"s{i}"}, actor="workflow") for i in range(3)]
    assert [e.seq for e in store.read_after("r1", seqs[0])] == seqs[1:]
    assert store.last_seq("r1") == seqs[-1]
    assert store.last_seq("missing") == 0


def test_runs_do_not_see_each_other(store):
    _append(store, run_id="a")
    _append(store, run_id="b")
    assert [e.run_id for e in store.run_events("a")] == ["a"]


def test_unknown_type_is_refused_and_nothing_written(store):
    with pytest.raises(EventError, match="unknown event type"):
        _append(store, type="run.exploded", data={})
    assert store.run_events("r1") == []


def test_bad_data_is_refused_at_write_time(store):
    with pytest.raises(EventError):
        _append(store, type="run.finished", data={"status": "maybe", "reason": "x"})
    with pytest.raises(EventError):
        _append(store, type="scanner.finished", data={"scanner": "osv"})  # missing fields
    assert store.run_events("r1") == []


def test_extra_fields_are_refused(store):
    with pytest.raises(EventError):
        _append(store, type="step.started", data={"step": "x", "content": "file body"}, actor="workflow")


def test_summary_longer_than_200_chars_is_refused(store):
    with pytest.raises(EventError):
        _append(
            store,
            type="tool.finished",
            data={"tool": "read", "args_summary": "x" * 201, "status": "ok", "duration_ms": 1},
            actor="agent:investigator",
        )


def test_ids_and_actor_are_checked(store):
    with pytest.raises(EventError, match="trace_id"):
        store.append(run_id="r1", type="step.started", actor="workflow", data={"step": "a"},
                     trace_id="xyz", span_id=SPAN)
    with pytest.raises(EventError, match="span_id"):
        store.append(run_id="r1", type="step.started", actor="workflow", data={"step": "a"},
                     trace_id=TRACE, span_id="short")
    with pytest.raises(EventError, match="actor"):
        _append(store, type="step.started", data={"step": "a"}, actor="Bot Name!")


def test_model_instance_of_wrong_type_is_refused(store):
    with pytest.raises(EventError, match="needs FindingAdded"):
        store.append(run_id="r1", type="finding.added", actor="scanner:osv",
                     data=RunCreated(source_url="https://github.com/a/b", kind="repo"),
                     trace_id=TRACE, span_id=SPAN)


def test_model_instance_is_accepted(store):
    seq = store.append(
        run_id="r1", type="finding.added", actor="scanner:skillspector",
        data=FindingAdded(scanner="skillspector", rule_id="E1", severity="HIGH", kind="data_exfiltration",
                          tier="block", file="SKILL.md", line=3),
        trace_id=TRACE, span_id=SPAN,
    )
    assert seq == 1


def test_parent_span_is_stored(store):
    _append(store, type="step.started", data={"step": "a"}, actor="workflow", parent_span_id="fedcba9876543210")
    assert store.read_after("r1")[0].parent_span_id == "fedcba9876543210"


def test_approval_lookup(store):
    _append(store, type="approval.requested", actor="agent:investigator",
            data={"approval_id": "ap1", "action": "write_file", "reason": "needs write"})
    assert store.find_approval("ap1").run_id == "r1"
    assert store.find_approval("nope") is None
    assert store.approval_resolved("ap1") is False
    _append(store, type="approval.resolved", data={"approval_id": "ap1", "action": "write_file",
            "reason": "needs write", "decision": "deny"})
    assert store.approval_resolved("ap1") is True


def test_db_is_wal_and_append_only_by_design(store, tmp_path):
    _append(store)
    conn = sqlite3.connect(tmp_path / "events.sqlite3")
    try:
        assert conn.execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal"
        idx = [r[1] for r in conn.execute("PRAGMA index_list(events)").fetchall()]
        assert "events_run_seq" in idx
    finally:
        conn.close()


def test_every_registered_type_has_a_model():
    # The 15 of the events design, source.fetched (the commit actually scanned),
    # finding.raised (the agent changed an existing finding), source.trust (facts about the source), and the
    # four of the multi-agent investigation: route.decided, worker.started, worker.finished, summary.published.
    assert len(EVENT_MODELS) == 23
    assert all(issubclass(m, BaseModel) for m in EVENT_MODELS.values())


def test_stop_reason_list_matches_harness_loop():
    from typing import get_args

    from core.events.models import AgentFinished
    from core.harness.loop import StopReason

    allowed = set(get_args(AgentFinished.model_fields["stop_reason"].annotation))
    assert allowed == {r.value for r in StopReason}
    assert len(allowed) == 13


def test_no_write_after_run_finished_except_resumed(store):
    from core.events.store import ConflictError

    _append(store)  # run.created
    _append(store, type="run.finished", data={"status": "failed", "reason": "boom"})
    with pytest.raises(ConflictError, match="already finished"):
        _append(store, type="step.started", data={"step": "late"}, actor="workflow")
    with pytest.raises(ConflictError):
        _append(store, type="run.finished", data={"status": "done", "reason": "again"})
    assert store.run_status("r1") == "failed"

    _append(store, type="run.resumed", data={"from_step": "s1", "from_turn": 3}, actor="workflow")
    assert store.run_status("r1") == "running"
    _append(store, type="step.started", data={"step": "s1"}, actor="workflow")  # allowed again
    _append(store, type="run.finished", data={"status": "done", "reason": "ok"})
    with pytest.raises(ConflictError, match="failed or stopped"):
        _append(store, type="run.resumed", data={"from_step": "s1", "from_turn": 4}, actor="workflow")


def test_resume_needs_a_failed_or_stopped_run(store):
    from core.events.store import ConflictError

    _append(store)
    with pytest.raises(ConflictError, match="only reopens a failed or stopped run"):
        _append(store, type="run.resumed", data={"from_step": "s1", "from_turn": None}, actor="workflow")


def test_gaps_lines_are_capped_at_200_chars(store):
    from core.events.models import ScannerFinished

    base = dict(scanner="osv", version="1", status="ok", duration_ms=1, scanned_count=1)
    ScannerFinished(**base, gaps=["x" * 200])
    with pytest.raises(ValueError):
        ScannerFinished(**base, gaps=["x" * 201])


def _verdict(**kw):
    data = {"label": "Cần xem kỹ", "scanned": ["skillspector 0.0 · 18 file"], "not_scanned": [], "errors": []}
    data.update(kw)
    return data


def test_verdict_lists_of_short_strings_are_accepted(store):
    seq = _append(store, type="verdict.decided", data=_verdict(not_scanned=["Lịch sử commit: không quét"]), actor="workflow")
    got = store.read_after("r1", seq - 1)[0].data
    assert got["not_scanned"] == ["Lịch sử commit: không quét"]
    assert got["errors"] == []


def test_verdict_counts_instead_of_lists_are_refused(store):
    with pytest.raises(EventError):
        _append(store, type="verdict.decided", data=_verdict(scanned=3), actor="workflow")


def test_verdict_line_longer_than_200_chars_is_refused(store):
    with pytest.raises(EventError):
        _append(store, type="verdict.decided", data=_verdict(errors=["x" * 201]), actor="workflow")


def test_verdict_more_than_200_lines_is_refused(store):
    with pytest.raises(EventError):
        _append(store, type="verdict.decided", data=_verdict(not_scanned=["dòng"] * 201), actor="workflow")
    seq = _append(store, type="verdict.decided", data=_verdict(not_scanned=["dòng"] * 200), actor="workflow")
    assert seq > 0


def test_verdict_missing_list_is_refused(store):
    data = _verdict()
    del data["errors"]
    with pytest.raises(EventError):
        _append(store, type="verdict.decided", data=data, actor="workflow")


def test_finished_then_resumed_then_finished_replays_in_order(store):
    _append(store, type="run.finished", data={"status": "stopped", "reason": "dừng"}, actor="user")
    _append(store, type="run.resumed", data={"from_step": "scan_security", "from_turn": 2}, actor="workflow")
    last = _append(store, type="run.finished", data={"status": "done", "reason": "completed"}, actor="workflow")
    types = [e.type for e in store.run_events("r1")]
    assert types == ["run.finished", "run.resumed", "run.finished"]
    assert store.last_seq("r1") == last
