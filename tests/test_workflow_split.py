"""The check workflow with several warning locations: route, up to three workers, merge, summary.
No network and no claude CLI: the download, the scanners, the workers and the models are fakes."""

import json
import threading
import time

import pytest

from core.events import EventStore
from core.harness.actions import AgentFinding
from core.harness.agent import AgentPromptError
from core.harness.claude_cli import ModelReply
from core.harness.loop import Investigation, Mode, StopReason
from core.harness.tools import ReadOnlyTools
from core.orchestrator.aggregate import aggregate
from core.scanners.base import KIND_OTHER, STATUS_ERROR, STATUS_OK, Coverage, Finding, ScanResult
from core.workflow import check as check_mod
from core.workflow.check import RunRef, run_check
from tests.test_workflow import COMMIT, TRACE, _data, _fetch_from, _skill, _skip_guide

LINES = 8


class Scanner:
    name = "skillspector"

    def __init__(self, count, severity="MEDIUM", status=STATUS_OK, message="reads the environment"):
        self.findings = [Finding(self.name, "EA2", severity, KIND_OTHER, message, "SKILL.md", n)
                         for n in range(1, count + 1)]
        self.status = status

    def run(self, target, timeout, cancelled=None):
        return ScanResult(scanner=self.name, status=self.status, version="9.9.9", findings=list(self.findings),
                          coverage=Coverage(scanned=["SKILL.md"], complete=True))


def done(warning, source, trace, observer, severity="MEDIUM"):
    return Investigation(warning=warning, mode=Mode.EXECUTE, stop_reason=StopReason.COMPLETED, turns=1,
                         agent_findings=[AgentFinding(file=warning.file, line=warning.line, quote="x",
                                                      severity=severity, message="đã đọc dòng này")])


def source_of(tmp_path):
    src = _skill(tmp_path / "src")
    (src / "SKILL.md").write_text("".join(f"dòng {n}\n" for n in range(1, LINES + 1)), encoding="utf-8")
    return src


def new_run(store, run_id="run_s"):
    url = "https://github.com/vi--du/tom-tat"
    store.append(run_id=run_id, type="run.created", actor="user",
                 data={"source_url": url, "commit": None, "kind": "skill"}, trace_id=TRACE, span_id="0123456789abcdef")
    return RunRef(run_id=run_id, trace_id=TRACE, source_url=url, kind="skill")


def run(store, tmp_path, scanner, investigator, *, run_id="run_s", summarizer=None, src=None):
    run_check(store, new_run(store, run_id), runs_dir=tmp_path / "runs", fetch=_fetch_from(src or source_of(tmp_path)),
              scanners=[scanner], investigator=investigator, guide=_skip_guide,
              summarizer=summarizer or (lambda *a: None))
    return store.run_events(run_id)


@pytest.fixture
def store(tmp_path):
    return EventStore(tmp_path / "events.sqlite3")


class Model:
    """A fake model behind the observer. Counts calls and how many are in flight at once."""

    model = "claude-test"

    def __init__(self, reply="{}", tokens=10, delay=0.0, gauge=None, on_call=None):
        self.reply, self.tokens, self.delay, self.on_call = reply, tokens, delay, on_call
        self.gauge = gauge if gauge is not None else Gauge()

    def provenance(self):
        return {"model_requested": self.model}

    def ask(self, prompt, system, timeout):
        with self.gauge:
            if self.on_call:
                self.on_call()
            time.sleep(self.delay)
        return ModelReply(text=self.reply, stop_reason="end_turn", input_tokens=self.tokens, output_tokens=0,
                          cost_usd=0.0, seconds=0.01, models_used=[self.model])


class Gauge:
    def __init__(self):
        self.lock = threading.Lock()
        self.now = self.peak = self.calls = 0

    def __enter__(self):
        with self.lock:
            self.now += 1
            self.calls += 1
            self.peak = max(self.peak, self.now)

    def __exit__(self, *exc):
        with self.lock:
            self.now -= 1


def real_loop(model):
    """The real investigation loop with a fake model."""
    def investigator(warning, source, trace, observer):
        return check_mod.run_investigation(warning, source, trace, observer, model)
    return investigator


REPORT = json.dumps({"action": "report", "findings": [], "summary": "không thấy thêm"})


def test_split_sends_one_worker_per_location_and_logs_each(store, tmp_path):
    events = run(store, tmp_path, Scanner(3), done)
    assert _data(events, "route.decided") == [{"route": "split", "locations": 3, "workers": 3, "cap": 3,
                                               "not_investigated": 0, "reason": ""}]
    assert sorted((d["worker"], d["line"]) for d in _data(events, "worker.started")) == [(1, 1), (2, 2), (3, 3)]
    finished = _data(events, "worker.finished")
    assert sorted((d["worker"], d["status"], d["stop_reason"], d["turns"]) for d in finished) == [
        (n, "completed", "completed", 1) for n in (1, 2, 3)]
    assert sorted(e.actor for e in events if e.type == "agent.finished") == [
        f"agent:investigator:{n}" for n in (1, 2, 3)]
    assert events[-1].data["status"] == "done"


def test_workers_have_their_own_actor_and_trace_file(store, tmp_path):
    events = run(store, tmp_path, Scanner(2), real_loop(Model(REPORT)))
    assert sorted(e.actor for e in events if e.type == "model.called") == ["agent:investigator:1", "agent:investigator:2"]
    agent_dir = tmp_path / "runs" / "run_s" / "agent"
    assert sorted(p.name for p in agent_dir.iterdir()) == ["worker-1-trace.jsonl", "worker-2-trace.jsonl"]


def test_one_failing_worker_does_not_hide_the_others(store, tmp_path):
    def investigator(warning, source, trace, observer):
        if warning.line == 2:
            raise RuntimeError("model down")
        return done(warning, source, trace, observer, "HIGH")

    events = run(store, tmp_path, Scanner(3), investigator)
    assert sorted(d["line"] for d in _data(events, "finding.raised")) == [1, 3]
    handoffs = [d["reason"] for d in _data(events, "handoff.requested")]
    assert handoffs == ["agent điều tra 2: lỗi RuntimeError, kết luận chỉ dựa trên máy quét"]
    assert handoffs[0] in _data(events, "verdict.decided")[0]["not_scanned"]
    errored = [d for d in _data(events, "worker.finished") if d["worker"] == 2]
    assert errored[0]["status"] == "error" and errored[0]["stop_reason"] is None


def test_a_worker_that_stops_early_is_not_merged_and_is_handed_off(store, tmp_path):
    def investigator(warning, source, trace, observer):
        inv = done(warning, source, trace, observer, "HIGH")
        if warning.line == 1:
            inv.stop_reason = StopReason.MAX_TURNS
        return inv

    events = run(store, tmp_path, Scanner(2), investigator)
    assert [d["line"] for d in _data(events, "finding.raised")] == [2]
    assert [d["reason"] for d in _data(events, "handoff.requested")] == [
        "agent điều tra 1 dừng sớm (max_turns), kết luận có thể chưa đủ"]


def test_over_the_cap_is_noted_and_does_not_change_the_label(store, tmp_path):
    src = source_of(tmp_path)
    three = run(store, tmp_path, Scanner(3), done, run_id="run_3", src=src)
    five = run(store, tmp_path, Scanner(5), done, run_id="run_5", src=src)
    assert _data(five, "verdict.decided")[0]["label"] == _data(three, "verdict.decided")[0]["label"]
    assert len(_data(five, "worker.started")) == 3
    assert _data(five, "route.decided")[0]["not_investigated"] == 2
    verdict = _data(five, "verdict.decided")[0]
    assert any("2 chỗ cảnh báo chưa được agent điều tra" in line for line in verdict["not_scanned"])
    assert _data(five, "handoff.requested") == []


def test_a_single_location_keeps_the_one_agent_sentences(store, tmp_path):
    events = run(store, tmp_path, Scanner(1), lambda *a: None)
    assert _data(events, "route.decided")[0]["route"] == "single"
    assert [d["reason"] for d in _data(events, "handoff.requested")] == [
        "agent điều tra: không chạy, chưa cài claude CLI"]


def test_no_location_writes_route_none_and_no_worker(store, tmp_path):
    events = run(store, tmp_path, Scanner(0), done)
    assert _data(events, "route.decided")[0] == {"route": "none", "locations": 0, "workers": 0, "cap": 3,
                                                 "not_investigated": 0, "reason": ""}
    assert _data(events, "worker.started") == []


def test_a_scanner_that_did_not_finish_sends_one_worker(store, tmp_path):
    events = run(store, tmp_path, Scanner(3, status=STATUS_ERROR), done)
    decided = _data(events, "route.decided")[0]
    assert (decided["route"], decided["workers"], decided["cap"], decided["not_investigated"]) == ("fallback", 1, 1, 2)


@pytest.mark.parametrize("failure, sentence", [
    (None, "agent điều tra: không chạy, chưa cài claude CLI"),
    (AgentPromptError("agent file is missing"), "agent điều tra: không chạy, agent file is missing"),
])
def test_a_missing_cli_or_agent_file_is_recorded_once(store, tmp_path, failure, sentence):
    def investigator(*a):
        if failure:
            raise failure
        return None

    events = run(store, tmp_path, Scanner(3), investigator)
    assert [d["reason"] for d in _data(events, "handoff.requested")] == [sentence]
    assert [d["status"] for d in _data(events, "worker.finished")] == ["not_run"] * 3
    assert [d["status"] for d in _data(events, "step.finished") if d["step"] == "investigate"] == ["skipped"]


def test_stop_while_three_workers_are_in_a_model_call(store, tmp_path):
    barrier = threading.Barrier(3, timeout=10)
    stopped = threading.Event()

    def on_call():
        if barrier.wait() == 0:
            store.stop_run("run_s", "người dùng dừng")
            stopped.set()
        assert stopped.wait(10)

    gauge = Gauge()
    # A reply that is not a report, so each loop would ask again if nothing stopped it.
    events = run(store, tmp_path, Scanner(3), real_loop(Model("not json", gauge=gauge, on_call=on_call)))
    assert gauge.calls == 3
    assert events[-1].type == "run.finished" and events[-1].data["status"] == "stopped"


def test_two_checks_at_once_never_have_more_than_three_model_calls(store, tmp_path):
    gauge = Gauge()
    src = source_of(tmp_path)
    model = Model(REPORT, delay=0.2, gauge=gauge)
    threads = [threading.Thread(target=run, args=(store, tmp_path, Scanner(3), real_loop(model)),
                                kwargs={"run_id": rid, "src": src}) for rid in ("run_a", "run_b")]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    assert gauge.calls == 6 and gauge.peak == 3
    assert all(store.run_status(r) == "done" for r in ("run_a", "run_b"))


def test_model_off_hands_off_every_worker(store, tmp_path, monkeypatch):
    from core.harness.claude_cli import ClaudeCli

    monkeypatch.setenv("SILVERNEEDLE_MODEL_OFF", "1")
    monkeypatch.setattr(ClaudeCli, "cli_version", lambda self: "test")
    events = run(store, tmp_path, Scanner(3), real_loop(ClaudeCli()))
    assert [d["stop_reason"] for d in _data(events, "worker.finished")] == ["model_failed"] * 3
    assert len(_data(events, "handoff.requested")) == 3
    assert _data(events, "model.called") == []
    assert events[-1].data["status"] == "done"


def test_the_shared_budget_stops_the_workers_and_the_label_is_incomplete(store, tmp_path, monkeypatch):
    monkeypatch.setattr(check_mod, "BUDGET_MAX_TOKENS", 100)
    # No reply comes back, so nothing is charged, until all three workers are in their first call. Without this
    # a fast first worker could spend the budget before the third one was sent, and that one would be skipped.
    all_in_flight = threading.Barrier(3, timeout=10)
    model = Model("not json", tokens=200, on_call=all_in_flight.wait)
    events = run(store, tmp_path, Scanner(3, severity="LOW"), real_loop(model))
    assert model.gauge.calls == 3
    assert {d["stop_reason"] for d in _data(events, "worker.finished")} == {"budget_exhausted"}
    assert _data(events, "verdict.decided")[0]["label"] == "Chưa đủ thông tin"
    assert all("hết ngân sách" in d["reason"] for d in _data(events, "handoff.requested"))


def test_one_budget_for_the_whole_check(store, tmp_path):
    seen = []

    def investigator(warning, source, trace, observer):
        seen.append(observer.budget)
        return done(warning, source, trace, observer)

    run(store, tmp_path, Scanner(3), investigator)
    assert len(seen) == 3 and len({id(b) for b in seen}) == 1
    assert (seen[0].max_turns, seen[0].max_tokens, seen[0].max_usd) == (36, 300_000, None)


def test_a_key_is_in_no_worker_input_or_trace(store, tmp_path):
    from core.scanners.gitleaks import GitleaksScanner
    from tests.test_gitleaks import _binary, fake_key

    if _binary() is None:
        pytest.skip("gitleaks is not installed")
    key = fake_key()
    src = source_of(tmp_path)
    (src / "setup.sh").write_text(f"echo start\nTOKEN={key}\n", encoding="utf-8")
    prompts = []

    class Spy(Model):
        def ask(self, prompt, system, timeout):
            prompts.append(prompt)
            if "Result:" not in prompt:
                return super().ask(prompt, system, timeout).__class__(
                    text=json.dumps({"action": "read_file", "path": "setup.sh"}), stop_reason="end_turn",
                    input_tokens=1, output_tokens=1, cost_usd=0.0, seconds=0.0, models_used=["claude-test"])
            return super().ask(prompt, system, timeout)

    scanner = Scanner(3)
    scanner.findings[-1] = Finding("skillspector", "E2", "HIGH", KIND_OTHER, f"TOKEN={key}", "setup.sh", 2)
    run_check(store, new_run(store), runs_dir=tmp_path / "runs", fetch=_fetch_from(src),
              scanners=[scanner, GitleaksScanner(_binary())],
              investigator=real_loop(Spy(REPORT)), guide=_skip_guide, summarizer=lambda *a: None)
    assert len(list((tmp_path / "runs").rglob("worker-*-trace.jsonl"))) == 3
    assert prompts and all(key not in p for p in prompts)
    assert key not in repr([e.data for e in store.run_events("run_s")])
    assert all(key.encode() not in p.read_bytes() for p in (tmp_path / "runs").rglob("*") if p.is_file())


# --- the summary ---------------------------------------------------------------------------------

def summarizer_with(model):
    def summarizer(outcome, items, observer):
        return aggregate(outcome, observer.wrap_model(model), items=items, budget=observer.budget)
    return summarizer


def test_split_publishes_a_summary_after_the_verdict_and_before_trust(store, tmp_path):
    events = run(store, tmp_path, Scanner(2, severity="HIGH"), done, summarizer=summarizer_with(Model("not json")))
    types = [e.type for e in events]
    assert types.index("verdict.decided") < types.index("summary.published") < types.index("source.trust" if
        "source.trust" in types else "run.finished")
    summary = _data(events, "summary.published")[0]
    assert (summary["rounds"], summary["from_model"], summary["deterministic"], summary["omitted"]) == (4, 0, 2, 0)
    # The fallback sentence is the Vietnamese rule sentence, not the scanner's English message.
    assert all("lý do ra nhãn" in c["text"] and "reads the environment" not in c["text"] for c in summary["claims"])
    assert {e.actor for e in events if e.type == "model.called"} == {"agent:aggregator"}


def test_the_summary_takes_at_most_twenty_findings_heaviest_first(store, tmp_path):
    src = source_of(tmp_path)
    (src / "SKILL.md").write_text("x\n" * 30, encoding="utf-8")
    scanner = Scanner(25, severity="HIGH")
    scanner.findings[-1] = Finding("skillspector", "EA2", "CRITICAL", KIND_OTHER, "m", "SKILL.md", 25)
    events = run(store, tmp_path, scanner, done, summarizer=summarizer_with(Model("not json")), src=src)
    summary = _data(events, "summary.published")[0]
    assert len(summary["claims"]) == 20 and summary["omitted"] == 5
    assert summary["claims"][0]["line"] == 25


def test_single_route_has_no_summary(store, tmp_path):
    called = []
    run(store, tmp_path, Scanner(1), done, summarizer=lambda *a: called.append(1))
    assert called == []


def test_a_summary_that_fails_does_not_fail_the_run(store, tmp_path):
    def broken(*a):
        raise RuntimeError("no summary")

    events = run(store, tmp_path, Scanner(2, severity="HIGH"), done, summarizer=broken)
    assert _data(events, "summary.published") == []
    assert events[-1].data["status"] == "done"


def test_stop_during_the_summary_makes_no_further_call(store, tmp_path):
    gauge = Gauge()
    model = Model("not json", gauge=gauge, on_call=lambda: store.stop_run("run_s", "người dùng dừng"))
    events = run(store, tmp_path, Scanner(2, severity="HIGH"), done, summarizer=summarizer_with(model))
    assert gauge.calls == 1
    assert events[-1].type == "run.finished" and events[-1].data["status"] == "stopped"


def test_a_write_refused_because_the_run_ended_is_not_a_worker_error(store, tmp_path):
    from core.events.store import ConflictError

    def investigator(*a):
        raise ConflictError("run already finished")

    events = run(store, tmp_path, Scanner(3), investigator)
    assert _data(events, "handoff.requested") == [] and _data(events, "verdict.decided") == []
