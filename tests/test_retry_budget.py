"""Retries, transient versus permanent failures, and the shared budget. Scripted fakes only; no claude process."""

import json
import random
import threading
from pathlib import Path

import pytest

from core.harness import claude_cli as C
from core.harness.budget import Budget
from core.harness.claude_cli import ModelError, ModelReply
from core.harness.loop import Investigation, Limits, Mode, StopReason, Warning, investigate
from core.harness.tools import ReadOnlyTools, ToolError
from core.orchestrator import dispatch as D
from core.orchestrator.faults import FaultModel, FaultTools
from core.scanners.base import KIND_CREDENTIAL_ACCESS, STATUS_OK, Coverage, Finding, ScanResult

WARNING = Warning(file="SKILL.md", line=2, severity="HIGH", kind=KIND_CREDENTIAL_ACCESS, message="m")
REPORT = json.dumps({
    "action": "report",
    "findings": [{"file": "SKILL.md", "line": 2, "quote": "line two", "severity": "HIGH", "message": "m"}],
    "summary": "The line reads a key file.",
})
READ = json.dumps({"action": "read_file", "path": "SKILL.md", "start_line": 1})
LIST_OUTSIDE = json.dumps({"action": "list_files", "path": ".."})


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


class ScriptedModel:
    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = 0

    def ask(self, prompt, system, timeout):
        self.calls += 1
        item = self.replies.pop(0) if self.replies else R(REPORT)
        if isinstance(item, Exception):
            raise item
        return item


def R(text, tokens=10):
    return ModelReply(text=text, stop_reason="end_turn", input_tokens=tokens, output_tokens=tokens,
                      cost_usd=0.01, seconds=0.1)


class FlakyTools:
    """Wraps ReadOnlyTools; raises OSError for the first `fail` calls of read_file."""

    def __init__(self, inner, fail):
        self.inner = inner
        self.fail = fail
        self.read_calls = 0

    def read_file(self, path, start_line=1):
        self.read_calls += 1
        if self.read_calls <= self.fail:
            raise OSError("file is locked")
        return self.inner.read_file(path, start_line)

    def __getattr__(self, name):
        return getattr(self.inner, name)


@pytest.fixture
def target(tmp_path):
    (tmp_path / "SKILL.md").write_text("line one\nline two\nline three\n", encoding="utf-8")
    return ReadOnlyTools(tmp_path)


def run(tools, replies, *, budget=None, limits=Limits(), sleeps=None):
    sleeps = [] if sleeps is None else sleeps
    model = ScriptedModel(replies)
    result = investigate(WARNING, tools, model, limits, mode=Mode.EXECUTE, sleep=sleeps.append,
                         clock=Clock(), rng=random.Random(0), budget=budget)
    return result, model


# --- Budget ---------------------------------------------------------------------------------

def test_budget_reports_each_cap_when_spent():
    b = Budget(max_turns=2)
    assert b.exhausted() is None
    b.charge(2, 0, 0.0)
    assert b.exhausted() == "turn budget of 2 spent"
    t = Budget(max_tokens=100)
    t.charge(1, 100, None)
    assert t.exhausted() == "token budget of 100 spent"
    u = Budget(max_usd=0.5)
    u.charge(1, 1, 0.5)
    assert u.exhausted() == "USD budget of 0.50 spent"


def test_usd_cap_is_not_enforced_once_a_reply_had_no_cost():
    b = Budget(max_usd=0.5)
    b.charge(1, 1, None)
    b.charge(1, 1, 9.0)
    assert b.exhausted() is None


def test_budget_totals_are_exact_under_threads():
    b = Budget()

    def work():
        for _ in range(1000):
            b.charge(1, 2, 0.001)

    threads = [threading.Thread(target=work) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert b.turns == 8000 and b.tokens == 16000
    assert round(b.usd, 6) == 8.0


# --- the loop stops at a spent budget -------------------------------------------------------

def test_budget_spent_before_a_model_call_stops_the_run_and_keeps_the_partial_result(target):
    b = Budget(max_turns=2)
    result, model = run(target, [R(READ), R(READ), R(REPORT)], budget=b)
    assert result.stop_reason is StopReason.BUDGET_EXHAUSTED
    assert result.status == "partial"
    assert model.calls == 2  # the third call was never made
    assert result.turns == 2
    assert b.turns == 2


def test_one_budget_is_shared_between_two_investigations(target):
    b = Budget(max_turns=3)
    first, _ = run(target, [R(READ), R(REPORT)], budget=b)
    assert first.stop_reason is StopReason.COMPLETED
    second, model = run(target, [R(READ), R(REPORT)], budget=b)
    assert second.stop_reason is StopReason.BUDGET_EXHAUSTED
    assert model.calls == 1  # one turn was left, then the budget was spent
    assert b.turns == 3


def test_a_reply_charges_the_budget_once_with_its_tokens_and_cost(target):
    b = Budget()
    result, _ = run(target, [R(REPORT, tokens=7)], budget=b)
    assert result.stop_reason is StopReason.COMPLETED
    assert (b.turns, b.tokens) == (1, 14)
    assert round(b.usd, 6) == 0.01


# --- model retries: transient is retried, permanent is not, nothing runs twice ---------------

def test_transient_model_error_is_retried_and_the_tool_runs_once(target):
    counted = {"n": 0}
    real = target

    class CountingTools:
        def __getattr__(self, name):
            return getattr(real, name)

        def read_file(self, path, start_line=1):
            counted["n"] += 1
            return real.read_file(path, start_line)

    sleeps = []
    result, model = run(CountingTools(), [ModelError("reset", transient=True), R(READ), R(REPORT)], sleeps=sleeps)
    assert result.stop_reason is StopReason.COMPLETED
    assert result.retries == 1
    assert len(sleeps) == 1
    assert model.calls == 3  # failed, read, report: the failed attempt was retried once
    assert counted["n"] == 1  # the read ran once; a retry does not repeat completed work
    assert result.turns == 2  # the failed attempt is not a turn


def test_permanent_model_error_is_not_retried(target):
    sleeps = []
    result, model = run(target, [ModelError("budget exceeded", transient=False)], sleeps=sleeps)
    assert result.stop_reason is StopReason.MODEL_FAILED
    assert model.calls == 1
    assert sleeps == []


def test_model_retries_are_limited(target):
    sleeps = []
    errors = [ModelError("reset", transient=True) for _ in range(10)]
    result, model = run(target, errors, sleeps=sleeps)
    assert result.stop_reason is StopReason.MODEL_FAILED
    assert model.calls == Limits().max_model_retries + 1
    assert len(sleeps) == Limits().max_model_retries


# --- tool retries: only transient read failures, with backoff -------------------------------

def test_transient_tool_failure_is_retried_with_backoff_then_succeeds(target):
    flaky = FlakyTools(target, fail=1)
    sleeps = []
    result, _ = run(flaky, [R(READ), R(REPORT)], sleeps=sleeps)
    assert result.stop_reason is StopReason.COMPLETED
    assert flaky.read_calls == 2
    assert len(sleeps) == 1 and sleeps[0] > 0
    assert result.trace[0]["tool_retries"] == 1
    assert result.trace[0]["outcome"] == "ok"


def test_tool_failure_that_keeps_happening_stops_after_the_limit_and_counts_once(target):
    flaky = FlakyTools(target, fail=100)
    sleeps = []
    result, _ = run(flaky, [R(READ), R(REPORT)], sleeps=sleeps)
    assert flaky.read_calls == 1 + Limits().max_tool_retries  # one call and its retries, no more
    assert len(sleeps) == Limits().max_tool_retries
    assert result.trace[0]["outcome"] == "tool_error"
    assert "transient read failure after 2 retries" in result.trace[0]["detail"]


def test_refusal_is_permanent_and_not_retried(target):
    sleeps = []
    result, _ = run(target, [R(LIST_OUTSIDE), R(REPORT)], sleeps=sleeps)
    assert sleeps == []
    assert result.trace[0]["outcome"] == "tool_error"
    assert "tool_retries" not in result.trace[0]


# --- the dispatcher and the best result under a spent budget --------------------------------

def F(line, severity="HIGH"):
    return Finding(scanner="skillspector", rule_id="R", severity=severity, kind=KIND_CREDENTIAL_ACCESS,
                   message="m", file="SKILL.md", line=line)


def scan(findings):
    return ScanResult(scanner="skillspector", status=STATUS_OK, coverage=Coverage(complete=True), findings=findings)


def done(warning, stop=StopReason.COMPLETED):
    return Investigation(warning=warning, mode=Mode.EXECUTE, stop_reason=stop, turns=1)


def test_spent_budget_skips_every_worker_and_keeps_the_scanner_findings():
    calls = []

    def worker(warning, index):
        calls.append(index)
        return done(warning)

    findings = [F(1), F(2)]
    outcome = D.check([scan(findings)], worker, lambda rel: True, budget=Budget(max_turns=0))
    assert calls == []
    assert outcome.status == "budget_exhausted"
    assert [f.severity for f in outcome.merged.findings] == ["HIGH", "HIGH"]
    assert outcome.merged.incomplete == [
        "worker 1 không chạy: turn budget of 0 spent",
        "worker 2 không chạy: turn budget of 0 spent",
    ]


def test_a_worker_stopped_by_the_budget_is_reported_with_the_status():
    def worker(warning, index):
        return done(warning, stop=StopReason.BUDGET_EXHAUSTED)

    outcome = D.check([scan([F(1)])], worker, lambda rel: True, budget=Budget())
    assert outcome.status == "budget_exhausted"
    assert outcome.merged.incomplete == ["worker 1 dừng sớm (budget_exhausted)"]


def test_no_budget_spent_keeps_the_completed_status():
    outcome = D.check([scan([F(1)])], lambda w, i: done(w), lambda rel: True, budget=Budget(max_turns=5))
    assert outcome.status == "completed"


# --- deliberate faults ----------------------------------------------------------------------

def test_fault_model_fails_its_first_calls_then_passes_through():
    class Inner:
        def __init__(self):
            self.calls = 0

        def ask(self, prompt, system, timeout):
            self.calls += 1
            return R("ok")

    inner = Inner()
    events = []
    model = FaultModel(inner, fail_first=2, worker=1, log=events.append)
    with pytest.raises(ModelError) as first:
        model.ask("p", "s", 1)
    assert first.value.transient is True
    with pytest.raises(ModelError):
        model.ask("p", "s", 1)
    assert model.ask("p", "s", 1).text == "ok"
    assert inner.calls == 1
    assert [e["kind"] for e in events] == ["model_transient", "model_transient"]
    assert all("deliberate" in e["note"] for e in events)


def test_fault_tools_fail_first_then_loop_retries_and_succeeds(target):
    events = []
    tools = FaultTools(target, fail_first=1, worker=1, log=events.append)
    sleeps = []
    result, _ = run(tools, [R(READ), R(REPORT)], sleeps=sleeps)
    assert result.stop_reason is StopReason.COMPLETED
    assert result.trace[0]["tool_retries"] == 1
    assert events[0]["kind"] == "tool_transient" and events[0]["tool"] == "read_file"


# --- CLI failure classification -------------------------------------------------------------

class Proc:
    def __init__(self, returncode=0, stdout="", stderr=""):
        self.returncode, self.stdout, self.stderr = returncode, stdout, stderr


@pytest.fixture
def cli(tmp_path, monkeypatch):
    seen = {}

    def fake_run(args, **kw):
        return seen["proc"]

    monkeypatch.setattr(C.subprocess, "run", fake_run)
    return C.ClaudeCli(workdir=tmp_path / "cwd"), seen


def test_nonzero_exit_with_budget_text_is_permanent(cli):
    client, seen = cli
    seen["proc"] = Proc(returncode=1, stderr="Error: max budget exceeded")
    with pytest.raises(ModelError) as exc:
        client.ask("p", "s", 30)
    assert exc.value.transient is False


def test_nonzero_exit_with_login_text_is_permanent(cli):
    client, seen = cli
    seen["proc"] = Proc(returncode=1, stderr="Not logged in · Please run /login")
    with pytest.raises(ModelError) as exc:
        client.ask("p", "s", 30)
    assert exc.value.transient is False


def test_nonzero_exit_without_a_known_cause_is_transient(cli):
    client, seen = cli
    seen["proc"] = Proc(returncode=1, stderr="connection reset by peer")
    with pytest.raises(ModelError) as exc:
        client.ask("p", "s", 30)
    assert exc.value.transient is True


def test_is_error_with_budget_subtype_is_permanent(cli):
    client, seen = cli
    seen["proc"] = Proc(stdout=json.dumps({"is_error": True, "subtype": "error_max_budget_usd", "result": ""}))
    with pytest.raises(ModelError) as exc:
        client.ask("p", "s", 30)
    assert exc.value.transient is False


def test_timeout_stays_transient(cli, monkeypatch):
    client, _ = cli

    def boom(args, **kw):
        raise C.subprocess.TimeoutExpired(args, 1)

    monkeypatch.setattr(C.subprocess, "run", boom)
    with pytest.raises(ModelError) as exc:
        client.ask("p", "s", 1)
    assert exc.value.transient is True



def test_unrecognized_model_printed_before_the_json_is_permanent(cli):
    client, seen = cli
    seen["proc"] = Proc(stdout='[claude-code:unrecognized_model] {"model":"x"}\n{"is_error": false}')
    with pytest.raises(ModelError) as exc:
        client.ask("p", "s", 30)
    assert exc.value.transient is False


def test_report_names_each_warning_that_no_worker_looked_at_and_why():
    from core.orchestrator import run as R

    findings = [F(1), F(2), F(3), F(4)]
    outcome = D.check([scan(findings)], lambda w, i: done(w), lambda rel: True, budget=Budget(max_turns=0))
    report = R._report(outcome, "REVIEW", "REVIEW", 4, Budget(max_turns=0))
    assert report["budget_status"] == "budget_exhausted"
    assert report["budget"]["max_turns"] == 0
    reasons = [row["reason"] for row in report["not_investigated"]]
    assert reasons == ["over the cap of 3 workers"] + ["turn budget of 0 spent"] * 3
    assert all(w["status"] is None and w["skipped"] for w in report["workers"])


def test_a_model_that_gives_up_after_retries_reports_the_retries_in_the_result_and_trace(target, tmp_path):
    errors = [ModelError("reset", transient=True) for _ in range(10)]
    trace = tmp_path / "trace.jsonl"
    model = ScriptedModel(errors)
    result = investigate(WARNING, target, model, Limits(), mode=Mode.EXECUTE, sleep=lambda s: None,
                         clock=Clock(), rng=random.Random(0), trace_path=trace)
    assert result.stop_reason is StopReason.MODEL_FAILED
    assert result.retries == Limits().max_model_retries == 3
    row = json.loads(trace.read_text(encoding="utf-8").splitlines()[-1])
    assert row["retries"] == 3
