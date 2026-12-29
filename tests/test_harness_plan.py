"""Plan with done_when rules and replans: a failed step is checked in code and may be run again once.

Everything here uses scripted fake models and fake scanners. No claude or SkillSpector process is
started. Each test writes only under pytest's tmp_path.
"""

import json

import pytest

from core.harness import run as run_mod
from core.harness import runstore as S
from core.harness.agent import load_agent_prompt
from core.harness.claude_cli import ModelReply
from core.harness.loop import Limits, StopReason, Warning
from core.harness.runstore import RunDir
from core.scanners.base import Coverage, Finding, ScanResult

WARNING = Warning(file="SKILL.md", line=1, severity="HIGH", kind="credential_access", message="reads ssh key")
READ = json.dumps({"action": "read_file", "path": "SKILL.md"})
LIST = json.dumps({"action": "list_files", "path": "."})
REPORT = json.dumps({
    "action": "report",
    "findings": [{"file": "SKILL.md", "line": 2, "quote": "line two", "severity": "HIGH", "message": "reads ssh key"}],
    "summary": "The line reads a key file.",
})


def R(text, stop="end_turn", tokens=10):
    return ModelReply(text=text, stop_reason=stop, input_tokens=tokens, output_tokens=tokens,
                      cost_usd=0.0, seconds=0.1, models_used=["claude-haiku-5-5"])


class Crash(Exception):
    """Stands in for the process being stopped in the middle of a turn."""


class ScriptModel:
    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = 0

    def ask(self, prompt, system, timeout):
        self.calls += 1
        item = self.replies.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


class NoCall:
    def ask(self, *args, **kwargs):
        raise AssertionError("the model must not be called here")


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


class SequenceScanner:
    """Returns the given scan statuses in order; the last one repeats. Records the timeout of each call."""

    name = "fake"

    def __init__(self, statuses, warn=None):
        self.statuses = list(statuses)
        self.timeouts = []
        self.warn = (statuses[0] == "ok") if warn is None else warn  # whether the scan yields a warning to follow

    def run(self, target, timeout):
        self.timeouts.append(timeout)
        status = self.statuses.pop(0) if len(self.statuses) > 1 else self.statuses[0]
        findings = [Finding(scanner="fake", rule_id="R1", severity="HIGH", kind="credential_access",
                            message="reads ssh key", file="SKILL.md", line=1)] if self.warn else []
        return ScanResult(
            scanner="fake", status=status, version="1.0", duration_seconds=0.25,
            findings=findings, coverage=Coverage(scanned=["SKILL.md"], gaps=[], complete=status == "ok"),
        )


@pytest.fixture
def target(tmp_path):
    folder = tmp_path / "target"
    folder.mkdir()
    (folder / "SKILL.md").write_text("line one\nline two\nline three\n", encoding="utf-8")
    return folder


def _check(target, run_dir, model, scanner, limits=None, scan_timeout=100.0):
    return run_mod.run_check(
        target, scanner=scanner, model=model, model_name="claude-haiku-5-5",
        limits=limits or Limits(), agent=load_agent_prompt(), run_dir=RunDir(run_dir),
        clock=Clock(), sleep=lambda s: None, scan_timeout=scan_timeout,
    )


def _events(run_dir):
    lines = (run_dir / "run.log.jsonl").read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines]


def _plan(run_dir):
    return json.loads((run_dir / "plan.json").read_text(encoding="utf-8"))


def _state(run_dir):
    return json.loads((run_dir / "state.json").read_text(encoding="utf-8"))


# --- the rule and the plan -----------------------------------------------------------------

def test_every_step_has_a_done_when_rule_in_the_plan(target, tmp_path):
    run_dir = tmp_path / "run"
    _check(target, run_dir, ScriptModel([R(REPORT)]), SequenceScanner(["ok"]))
    plan = _plan(run_dir)
    assert [s["name"] for s in plan["steps"]] == ["scan", "investigate", "verdict"]
    for step in plan["steps"]:
        assert step["done_when"]["field"] and step["done_when"]["in"], step
    assert plan["revision"] == 1
    assert plan["replans"] == []
    assert plan["adjust"] == {"scan_timeout": 1.0, "max_turns": 1.0, "max_seconds": 1.0}


def test_a_step_with_its_rule_met_is_logged_as_met(target, tmp_path):
    run_dir = tmp_path / "run"
    _check(target, run_dir, ScriptModel([R(REPORT)]), SequenceScanner(["ok"]))
    finished = [e["data"] for e in _events(run_dir) if e["type"] == "step.finished"]
    assert [d["status"] for d in finished] == ["done", "done", "done"]
    assert all(d["done_when"] == "met" for d in finished)
    assert not any(e["type"] == "plan.replanned" for e in _events(run_dir))


@pytest.mark.parametrize("rule,output,expected_reason", [
    ({"field": "status", "in": ["ok"]}, {"status": "ok"}, None),
    ({"field": "status", "in": ["ok"]}, {"status": "timeout"}, "status is 'timeout'"),
    ({"field": "status", "in": ["ok"]}, {}, "status is None"),
    ({"field": "status", "in": ["ok"]}, ["ok"], "output is not an object"),
    ({"field": "status", "in": ["completed", "not_run"]}, {"status": "partial"}, "status is 'partial'"),
])
def test_check_done_when_reports_the_reason_when_not_met(rule, output, expected_reason):
    reason = S.check_done_when(rule, output)
    if expected_reason is None:
        assert reason is None
    else:
        assert reason is not None and expected_reason in reason


# --- which failures have a replan -----------------------------------------------------------

def test_replan_table_covers_only_the_known_causes():
    fresh = S.fresh_plan_fields()
    assert S.replan_change("scan", {"status": "timeout"}, fresh)["adjust"] == "scan_timeout"
    assert S.replan_change("scan", {"status": "error"}, fresh) is None
    assert S.replan_change("investigate", {"status": "partial", "stop_reason": "max_turns"}, fresh) == {
        "adjust": "max_turns", "reason": "turn limit reached", "fresh": True,
    }
    assert S.replan_change("investigate", {"status": "partial", "stop_reason": "time_limit"}, fresh)["fresh"] is True
    assert S.replan_change("investigate", {"status": "partial", "stop_reason": "model_failed"}, fresh) is None
    assert S.replan_change("investigate", {"status": "partial", "stop_reason": "repeated_action"}, fresh) is None
    assert S.replan_change("verdict", {"after": "x"}, fresh) is None


def test_a_step_is_replanned_at_most_once():
    plan = S.fresh_plan_fields()
    change = S.replan_change("scan", {"status": "timeout"}, plan)
    S.apply_replan(plan, "scan", change)
    assert plan["revision"] == 2
    assert plan["adjust"]["scan_timeout"] == 2.0
    assert S.replan_change("scan", {"status": "timeout"}, plan) is None


# --- replans in a run ----------------------------------------------------------------------

def test_timed_out_scan_runs_again_once_with_double_timeout(target, tmp_path):
    run_dir = tmp_path / "run"
    scanner = SequenceScanner(["timeout", "ok"], warn=True)
    report = _check(target, run_dir, ScriptModel([R(REPORT)]), scanner, scan_timeout=100.0)

    assert scanner.timeouts == [100.0, 200.0]
    plan = _plan(run_dir)
    assert plan["revision"] == 2
    assert plan["replans"] == [{"revision": 2, "step": "scan", "reason": "scan timed out",
                                "adjust": "scan_timeout", "factor": 2.0}]
    state = _state(run_dir)
    assert state["steps"]["scan"]["status"] == "done"
    assert state["steps"]["scan"]["done_when"] is None
    replanned = [e["data"] for e in _events(run_dir) if e["type"] == "plan.replanned"]
    assert replanned == [{"step": "scan", "revision": 2, "reason": "scan timed out",
                          "adjust": "scan_timeout", "factor": 2.0}]
    assert report["investigation"]["status"] == "completed"


def test_scan_that_keeps_timing_out_is_replanned_once_then_marked_failed(target, tmp_path):
    run_dir = tmp_path / "run"
    scanner = SequenceScanner(["timeout"], warn=False)  # no warning to follow, so the agent step is not_run
    report = _check(target, run_dir, ScriptModel([]), scanner, scan_timeout=50.0)

    assert scanner.timeouts == [50.0, 100.0]
    assert _state(run_dir)["steps"]["scan"]["status"] == "failed"
    assert "status is 'timeout'" in _state(run_dir)["steps"]["scan"]["done_when"]
    assert report["after"] in ("Không nên cài", "Cần xem kỹ", "Chưa đủ thông tin", "Chưa thấy vấn đề trong phần đã quét")
    finished = [e["data"] for e in _events(run_dir) if e["type"] == "step.finished" and e["data"]["step"] == "scan"]
    assert finished[-1]["status"] == "failed" and finished[-1]["done_when"].startswith("not met:")
    assert _events(run_dir)[-1]["data"]["reason"] == "steps failed after replans: scan"


def test_scanner_error_has_no_replan_and_runs_once(target, tmp_path):
    run_dir = tmp_path / "run"
    scanner = SequenceScanner(["error"], warn=False)
    _check(target, run_dir, ScriptModel([]), scanner)
    assert scanner.timeouts == [100.0]
    assert _plan(run_dir)["revision"] == 1
    assert _state(run_dir)["steps"]["scan"]["status"] == "failed"


def test_partial_investigation_runs_again_fresh_with_more_turns(target, tmp_path):
    run_dir = tmp_path / "run"
    model = ScriptModel([R(LIST), R(READ), R(LIST), R(READ), R(REPORT)])
    report = _check(target, run_dir, model, SequenceScanner(["ok"]), limits=Limits(max_turns=2))

    assert model.calls == 5, "two turns of the first run, then three of the run that replaced it"
    assert report["investigation"]["status"] == "completed"
    assert report["investigation"]["turns"] == 3
    plan = _plan(run_dir)
    assert plan["adjust"]["max_turns"] == 2.0
    assert plan["replans"][0]["step"] == "investigate"
    assert plan["replans"][0]["reason"] == "turn limit reached"
    kept = sorted(p.name for p in (run_dir / "agent" / "revision-001").glob("turn-*.json"))
    assert kept == ["turn-001.json", "turn-002.json"], "the first attempt's turns are kept, not overwritten"
    # The run that ends at its report writes no checkpoint for that last turn (see loop.investigate).
    assert sorted(p.name for p in (run_dir / "agent").glob("turn-*.json")) == ["turn-001.json", "turn-002.json"]


def test_partial_investigation_with_a_cause_that_would_repeat_is_not_replanned(target, tmp_path):
    run_dir = tmp_path / "run"
    repeat = json.dumps({"action": "list_files", "path": "."})
    model = ScriptModel([R(repeat), R(repeat), R(repeat)])
    report = _check(target, run_dir, model, SequenceScanner(["ok"]), limits=Limits(max_identical=3))
    assert report["investigation"]["stop_reason"] == StopReason.REPEATED_ACTION.value
    assert _plan(run_dir)["revision"] == 1
    assert _state(run_dir)["steps"]["investigate"]["status"] == "failed"


# --- resume --------------------------------------------------------------------------------

def test_resume_after_a_replan_does_not_scan_again_or_replan_again(target, tmp_path):
    run_dir = tmp_path / "run"
    scanner = SequenceScanner(["timeout", "ok"], warn=True)
    with pytest.raises(Crash):
        _check(target, run_dir, ScriptModel([Crash("stopped")]), scanner)
    assert scanner.timeouts == [100.0, 200.0]

    report = _check(target, run_dir, ScriptModel([R(REPORT)]), scanner)
    assert scanner.timeouts == [100.0, 200.0], "the replanned scan is done and must not run again"
    assert _plan(run_dir)["revision"] == 2
    assert len(_plan(run_dir)["replans"]) == 1
    assert report["investigation"]["status"] == "completed"


def test_failed_step_with_no_replan_left_is_not_run_again_on_resume(target, tmp_path):
    run_dir = tmp_path / "run"
    scanner = SequenceScanner(["timeout"], warn=True)
    with pytest.raises(Crash):
        _check(target, run_dir, ScriptModel([Crash("stopped")]), scanner, scan_timeout=10.0)
    # The scan failed twice (the replan was spent) and the investigation was still running.
    assert scanner.timeouts == [10.0, 20.0]
    assert _state(run_dir)["steps"]["scan"]["status"] == "failed"

    _check(target, run_dir, ScriptModel([R(REPORT)]), scanner, scan_timeout=10.0)
    assert scanner.timeouts == [10.0, 20.0]


def test_folder_made_before_replans_existed_still_resumes(target, tmp_path):
    run_dir = tmp_path / "run"
    _check(target, run_dir, ScriptModel([R(REPORT)]), SequenceScanner(["ok"]))
    plan = _plan(run_dir)
    for key in ("revision", "adjust", "replans"):
        del plan[key]
    (run_dir / "plan.json").write_text(json.dumps(plan), encoding="utf-8")
    state = _state(run_dir)
    state["status"] = "running"
    state["steps"]["verdict"]["status"] = "pending"
    (run_dir / "state.json").write_text(json.dumps(state), encoding="utf-8")
    report = _check(target, run_dir, NoCall(), SequenceScanner(["ok"]))
    assert report["investigation"]["status"] == "completed"
    assert _plan(run_dir)["replans"] == []


def test_retire_turns_moves_the_first_attempt_out_of_the_way(tmp_path):
    rd = RunDir(tmp_path / "run")
    rd.write_turn(1, {"turn": 1})
    rd.write_turn(2, {"turn": 2})
    rd.retire_turns("revision-001")
    assert sorted(p.name for p in (tmp_path / "run" / "agent" / "revision-001").iterdir()) == [
        "turn-001.json", "turn-002.json"]
    assert not list((tmp_path / "run" / "agent").glob("turn-*.json"))


def test_crash_between_a_failed_step_and_its_replan_is_replanned_on_resume(target, tmp_path, monkeypatch):
    run_dir = tmp_path / "run"
    scanner = SequenceScanner(["timeout", "ok"], warn=True)
    real_apply = run_mod.apply_replan

    def stop_before_the_plan_changes(plan, step, change):
        raise Crash("stopped after the failure, before the replan was written")

    monkeypatch.setattr(run_mod, "apply_replan", stop_before_the_plan_changes)
    with pytest.raises(Crash):
        _check(target, run_dir, ScriptModel([R(REPORT)]), scanner, scan_timeout=100.0)
    assert _state(run_dir)["steps"]["scan"]["status"] == "failed"
    assert _plan(run_dir)["revision"] == 1

    monkeypatch.setattr(run_mod, "apply_replan", real_apply)
    report = _check(target, run_dir, ScriptModel([R(REPORT)]), scanner, scan_timeout=100.0)
    assert scanner.timeouts == [100.0, 200.0], "the failed scan is replanned on resume, not skipped"
    assert _plan(run_dir)["revision"] == 2
    assert report["investigation"]["status"] == "completed"
