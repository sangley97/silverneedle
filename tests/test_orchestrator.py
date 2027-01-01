"""Routing and dispatch, tested with fake workers. No claude process is started here."""

import json
import threading

import pytest

from core.harness.actions import AgentFinding
from core.harness.loop import Investigation, Limits, Mode, StopReason, Warning, investigate
from core.harness.run import pick_warning
from core.harness.tools import ReadOnlyTools
from core.orchestrator import dispatch as D
from core.orchestrator.route import FALLBACK_WORKERS, ROUTE_FALLBACK, ROUTE_NONE, ROUTE_SINGLE, ROUTE_SPLIT, route
from core.scanners.base import KIND_CREDENTIAL_ACCESS, Finding, STATUS_OK, STATUS_TIMEOUT, Coverage, ScanResult


def F(severity, file="SKILL.md", line=1, kind=KIND_CREDENTIAL_ACCESS, message="m"):
    return Finding(scanner="skillspector", rule_id="R", severity=severity, kind=kind, message=message,
                   file=file, line=line)


def done(warning, findings=(), stop=StopReason.COMPLETED):
    return Investigation(warning=warning, mode=Mode.EXECUTE, stop_reason=stop,
                         agent_findings=[AgentFinding(**f) for f in findings], turns=2, seconds=0.5)


def scan(findings):
    return ScanResult(scanner="skillspector", status=STATUS_OK, coverage=Coverage(complete=True), findings=findings)


def exists_all(_rel):
    return True


# --- routing -----------------------------------------------------------------------------

def test_no_finding_routes_to_none():
    r = route([])
    assert r.kind == ROUTE_NONE
    assert r.warnings == ()
    assert r.locations_total == 0


def test_two_findings_on_one_line_are_one_location_and_route_single():
    r = route([F("HIGH", line=3), F("MEDIUM", line=3)])
    assert r.kind == ROUTE_SINGLE
    assert len(r.warnings) == 1
    assert r.warnings[0].severity == "HIGH"  # the strongest of the two stands for the location


def test_two_locations_route_split_strongest_first():
    r = route([F("MEDIUM", file="a.py", line=5), F("CRITICAL", file="b.py", line=2)])
    assert r.kind == ROUTE_SPLIT
    assert [(w.file, w.severity) for w in r.warnings] == [("b.py", "CRITICAL"), ("a.py", "MEDIUM")]


def test_findings_without_a_file_are_each_their_own_location():
    r = route([F("HIGH", file=None, line=None), F("HIGH", file=None, line=None)])
    assert r.kind == ROUTE_SPLIT
    assert r.locations_total == 2


def test_first_warning_is_the_one_the_single_agent_path_picks():
    # Same tie rule as pick_warning(): the earlier finding wins among equal severities.
    cases = [
        [F("HIGH", line=9), F("HIGH", line=2), F("MEDIUM", line=1)],
        [F("MEDIUM", line=1), F("HIGH", line=4), F("HIGH", line=3), F("HIGH", line=4)],
        [F("LOW", line=1), F("MEDIUM", line=2), F("UNKNOWN", line=3)],
    ]
    for findings in cases:
        top = pick_warning(findings)
        assert route(findings).warnings[0] == top


# --- dispatch: the cap -------------------------------------------------------------------

def test_cap_is_three_and_the_rest_are_not_investigated():
    assert D.MAX_WORKERS == 3
    findings = [F("CRITICAL", line=1), F("HIGH", line=2), F("HIGH", line=3), F("MEDIUM", line=4), F("LOW", line=5)]
    calls = []

    def worker(warning, index):
        calls.append((index, warning.line))
        return done(warning)

    out = D.dispatch(route(findings), worker)
    assert len(out.sent) == 3
    assert sorted(i for i, _ in calls) == [1, 2, 3]
    assert [w.line for w in out.not_investigated] == [4, 5]
    assert len(calls) == 3


def test_no_more_than_three_workers_run_at_the_same_time():
    # The first three workers wait for each other. If they ran one after another the barrier
    # would break, so passing shows they overlapped, and the fourth must not start before one ends.
    findings = [F("HIGH", line=i) for i in range(1, 6)]
    barrier = threading.Barrier(3, timeout=10)
    lock = threading.Lock()
    active = {"now": 0, "max": 0}

    def worker(warning, index):
        with lock:
            active["now"] += 1
            active["max"] = max(active["max"], active["now"])
        if index <= 3:
            barrier.wait()
        with lock:
            active["now"] -= 1
        return done(warning)

    out = D.dispatch(route(findings), worker)
    assert active["max"] == 3
    assert len(out.sent) == 3


def test_no_worker_runs_on_none_route():
    def worker(warning, index):
        raise AssertionError("no worker should run")

    out = D.dispatch(route([]), worker)
    assert out.sent == []
    assert out.not_investigated == []


def test_a_failing_worker_is_recorded_by_type_only_and_the_others_still_merge():
    findings = [F("MEDIUM", file="a.py", line=1), F("MEDIUM", file="b.py", line=2)]

    def worker(warning, index):
        if index == 1:
            raise RuntimeError("secret detail /home/x/y")
        return done(warning, [{"file": "b.py", "line": 2, "quote": "q", "severity": "HIGH", "message": "worse"}])

    outcome = D.check([scan(findings)], worker, exists_all)
    assert outcome.merged.incomplete == ["worker 1 lỗi RuntimeError, kết luận chỉ dựa trên máy quét"]
    assert "secret" not in json.dumps(outcome.merged.incomplete)
    assert [f.severity for f in outcome.merged.findings] == ["MEDIUM", "HIGH"]


# --- merge: raise only, in plan order ----------------------------------------------------

def test_a_stopped_worker_is_not_merged_and_is_listed_as_incomplete():
    findings = [F("MEDIUM", file="a.py", line=1), F("MEDIUM", file="b.py", line=2)]

    def worker(warning, index):
        if index == 1:
            return done(warning, [{"file": "a.py", "line": 1, "quote": "q", "severity": "CRITICAL", "message": "x"}],
                        stop=StopReason.MAX_TURNS)
        return done(warning)

    outcome = D.check([scan(findings)], worker, exists_all)
    assert outcome.merged.incomplete == ["worker 1 dừng sớm (max_turns)"]
    assert [f.severity for f in outcome.merged.findings] == ["MEDIUM", "MEDIUM"]


def test_a_later_worker_cannot_lower_what_an_earlier_one_raised():
    findings = [F("MEDIUM", file="a.py", line=1), F("LOW", file="b.py", line=2)]
    first = [{"file": "a.py", "line": 1, "quote": "q", "severity": "CRITICAL", "message": "x"}]
    second = [{"file": "a.py", "line": 1, "quote": "q", "severity": "LOW", "message": "y"}]

    def worker(warning, index):
        return done(warning, first if index == 1 else second)

    outcome = D.check([scan(findings)], worker, exists_all)
    assert outcome.merged.findings[0].severity == "CRITICAL"


def test_a_worker_report_on_a_missing_file_is_dropped():
    findings = [F("HIGH", file="a.py", line=1), F("HIGH", file="b.py", line=2)]

    def worker(warning, index):
        return done(warning, [{"file": "nope.py", "line": 1, "quote": "q", "severity": "CRITICAL", "message": "x"}])

    outcome = D.check([scan(findings)], worker, lambda rel: rel != "nope.py")
    assert len(outcome.merged.dropped) == 2
    assert all(f.severity == "HIGH" for f in outcome.merged.findings)


def test_merge_order_follows_the_plan_not_the_finishing_order():
    # Worker 1 finishes last. Both workers report on the same line with different severities:
    # plan order means worker 1 merges first, then worker 2 can only keep or raise.
    findings = [F("MEDIUM", file="a.py", line=1), F("MEDIUM", file="b.py", line=2)]
    gate = threading.Event()

    def worker(warning, index):
        if index == 1:
            gate.wait(timeout=10)
            return done(warning, [{"file": "b.py", "line": 2, "quote": "q", "severity": "HIGH", "message": "1"}])
        out = done(warning, [{"file": "b.py", "line": 2, "quote": "q", "severity": "CRITICAL", "message": "2"}])
        gate.set()
        return out

    outcome = D.check([scan(findings)], worker, exists_all)
    assert [f.severity for f in outcome.merged.findings] == ["MEDIUM", "CRITICAL"]
    assert outcome.merged.applied[0].startswith("raised")


def test_label_is_not_lowered_by_a_worker_that_reports_less():
    findings = [F("HIGH", file="a.py", line=1), F("LOW", file="b.py", line=2)]

    def worker(warning, index):
        return done(warning, [{"file": "a.py", "line": 1, "quote": "q", "severity": "LOW", "message": "calm"}])

    outcome = D.check([scan(findings)], worker, exists_all)
    assert outcome.merged.findings[0].severity == "HIGH"
    # Both workers report on a.py:1 with LOW; each is logged as kept, and neither lowers it.
    assert outcome.merged.applied == ["kept R at a.py:1 as HIGH; agent said LOW"] * 2


# --- log -----------------------------------------------------------------------------------

def test_log_records_route_start_finish_and_merge():
    findings = [F("HIGH", file="a.py", line=1), F("HIGH", file="b.py", line=2)]
    events = []
    D.check([scan(findings)], lambda w, i: done(w), exists_all, log=events.append)
    kinds = [e["event"] for e in events]
    assert kinds[0] == "route.decided"
    assert kinds.count("worker.started") == 2
    assert kinds.count("worker.finished") == 2
    assert kinds[-1] == "dispatch.merged"
    decided = events[0]
    assert decided["route"] == "split" and decided["workers"] == 2 and decided["cap"] == 3
    finished = [e for e in events if e["event"] == "worker.finished"]
    assert all(e["status"] == "completed" and e["turns"] == 2 for e in finished)


def test_log_names_warnings_that_were_not_investigated():
    findings = [F("HIGH", line=i) for i in range(1, 5)]
    events = []
    D.check([scan(findings)], lambda w, i: done(w), exists_all, log=events.append)
    assert events[0]["not_investigated"] == 1
    assert events[-1]["not_investigated"] == 1


# --- with the real investigation loop (scripted model) -------------------------------------

REPORT = json.dumps({
    "action": "report",
    "findings": [{"file": "SKILL.md", "line": 2, "quote": "line two", "severity": "CRITICAL", "message": "reads a key"}],
    "summary": "The line reads a key file.",
})


class ScriptedModel:
    def __init__(self, reply):
        self.reply = reply

    def ask(self, prompt, system, timeout):
        from core.harness.claude_cli import ModelReply
        return ModelReply(text=self.reply, stop_reason="end_turn", input_tokens=10, output_tokens=5,
                          cost_usd=0.0, seconds=0.0)


def test_real_investigation_loop_runs_inside_each_worker(tmp_path):
    (tmp_path / "SKILL.md").write_text("line one\nline two\nline three\n", encoding="utf-8")
    tools = ReadOnlyTools(tmp_path)
    model = ScriptedModel(REPORT)
    findings = [F("HIGH", file="SKILL.md", line=2), F("MEDIUM", file="SKILL.md", line=3)]

    def worker(warning, index):
        return investigate(warning, tools, model, Limits(), mode=Mode.EXECUTE,
                           sleep=lambda s: None, clock=lambda: 0.0)

    outcome = D.check([scan(findings)], worker, lambda rel: (tmp_path / rel).is_file())
    assert outcome.route.kind == ROUTE_SPLIT
    assert outcome.merged.incomplete == []
    assert outcome.results[0].findings[0].severity == "CRITICAL"
    # The report covers line 2 only, so the scanner's MEDIUM on line 3 keeps its severity.
    assert outcome.results[0].findings[1].severity == "MEDIUM"
    assert outcome.results[0].findings[1].line == 3


@pytest.mark.parametrize("bad", [0, 4, 99])
def test_the_cap_cannot_be_raised_from_outside(bad):
    # The cap is a constant. dispatch() takes no worker count, so there is no argument to raise it with.
    import inspect
    assert "max_workers" not in inspect.signature(D.dispatch).parameters
    findings = [F("HIGH", line=i) for i in range(1, bad + 2)]
    out = D.dispatch(route(findings), lambda w, i: done(w))
    assert len(out.sent) == min(bad + 1, D.MAX_WORKERS)


# --- fallback branch: a scanner did not finish, so the router is not sure of the locations ------

def test_incomplete_scan_with_one_location_routes_fallback():
    r = route([F("HIGH", line=3)], scan_complete=False)
    assert r.kind == ROUTE_FALLBACK
    assert len(r.warnings) == 1
    assert r.reason != ""


def test_incomplete_scan_with_two_locations_sends_one_worker_and_records_the_rest():
    findings = [F("MEDIUM", file="a.py", line=5), F("CRITICAL", file="b.py", line=2)]
    r = route(findings, scan_complete=False)
    assert r.kind == ROUTE_FALLBACK
    assert r.locations_total == 2
    calls = []

    def worker(warning, index):
        calls.append(warning.file)
        return done(warning)

    out = D.dispatch(r, worker)
    assert calls == ["b.py"]  # the strongest warning only
    assert out.cap == FALLBACK_WORKERS == 1
    assert [w.file for w in out.not_investigated] == ["a.py"]


def test_incomplete_scan_without_findings_still_routes_none():
    assert route([], scan_complete=False).kind == ROUTE_NONE


def test_complete_scan_keeps_the_split_route():
    r = route([F("MEDIUM", file="a.py", line=5), F("CRITICAL", file="b.py", line=2)], scan_complete=True)
    assert r.kind == ROUTE_SPLIT


def test_check_takes_the_fallback_when_a_scanner_timed_out():
    findings = [F("HIGH", file="a.py", line=1), F("HIGH", file="b.py", line=1)]
    timed_out = ScanResult(scanner="skillspector", status=STATUS_TIMEOUT, findings=findings, coverage=Coverage())
    calls = []

    def worker(warning, index):
        calls.append(warning.file)
        return done(warning)

    out = D.check([timed_out], worker, exists_all)
    assert out.route.kind == ROUTE_FALLBACK
    assert len(calls) == 1


def test_check_keeps_the_split_when_every_scanner_finished():
    findings = [F("HIGH", file="a.py", line=1), F("HIGH", file="b.py", line=1)]
    out = D.check([scan(findings)], lambda warning, index: done(warning), exists_all)
    assert out.route.kind == ROUTE_SPLIT
    assert len(out.dispatch.sent) == 2


def test_a_passthrough_exception_ends_the_dispatch_instead_of_becoming_a_worker_error():
    from core.events.store import ConflictError

    chosen = route([Finding("s", "R", "HIGH", KIND_CREDENTIAL_ACCESS, "m", "a.py", n) for n in (1, 2)])

    def stopped(warning, index):
        raise ConflictError("run already finished")

    with pytest.raises(ConflictError):
        D.dispatch(chosen, stopped, passthrough=(ConflictError,))
    assert [run.error for run in D.dispatch(chosen, stopped).sent] == ["ConflictError", "ConflictError"]
