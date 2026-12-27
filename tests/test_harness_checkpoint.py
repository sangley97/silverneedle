"""Checkpoints and resume: the loop continues from a snapshot, and the run folder skips finished steps.

Everything here uses scripted fake models and a fake scanner. No claude process is started.
Each test writes only under pytest's tmp_path.
"""

import json

import pytest

from core.harness import run as run_mod
from core.harness import runstore as S
from core.harness.agent import load_agent_prompt
from core.harness.claude_cli import ModelReply
from core.harness.loop import Limits, Mode, StopReason, Warning, investigate
from core.harness.runstore import RunDir, RunMismatch, target_digest
from core.harness.tools import ReadOnlyTools
from core.scanners.base import Coverage, Finding, Gap, ScanResult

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
        self.prompts = []

    def ask(self, prompt, system, timeout):
        self.calls += 1
        self.prompts.append(prompt)
        item = self.replies.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


@pytest.fixture
def target(tmp_path):
    folder = tmp_path / "target"
    folder.mkdir()
    (folder / "SKILL.md").write_text("line one\nline two\nline three\n", encoding="utf-8")
    return folder


def _strip_clock(rows):
    return [{k: v for k, v in row.items() if k != "elapsed_s"} for row in rows]


# --- loop: snapshot and resume -----------------------------------------------------------

def test_resume_after_a_crash_matches_an_uninterrupted_run(target):
    clock = Clock()
    full = investigate(WARNING, ReadOnlyTools(target), ScriptModel([R(LIST), R(READ), R(REPORT)]),
                       Limits(), clock=clock, sleep=lambda s: None, mode=Mode.EXECUTE)

    snaps = []
    crashing = ScriptModel([R(LIST), R(READ), Crash("stopped")])
    with pytest.raises(Crash):
        investigate(WARNING, ReadOnlyTools(target), crashing, Limits(), clock=Clock(),
                    sleep=lambda s: None, checkpoint=snaps.append)
    assert [s["turns"] for s in snaps] == [1, 2]

    # The JSON round trip is what the run folder stores, so the test goes through it too.
    saved = json.loads(json.dumps(snaps[-1]))
    model = ScriptModel([R(REPORT)])
    resumed = investigate(WARNING, ReadOnlyTools(target), model, Limits(), clock=Clock(),
                          sleep=lambda s: None, resume=saved)

    assert model.calls == 1, "only the unfinished turn calls the model"
    assert resumed.stop_reason is StopReason.COMPLETED
    assert resumed.turns == full.turns == 3
    assert resumed.observations == full.observations
    assert _strip_clock(resumed.trace) == _strip_clock(full.trace)
    assert "Step 1." in model.prompts[0] and "Step 2." in model.prompts[0]


def test_resume_keeps_counters_so_limits_are_not_reset(target):
    snap = {"turns": 20, "trace": [], "history": []}
    model = ScriptModel([R(REPORT)])
    result = investigate(WARNING, ReadOnlyTools(target), model, Limits(max_turns=20), clock=Clock(),
                         sleep=lambda s: None, resume=snap)
    assert result.stop_reason is StopReason.MAX_TURNS
    assert model.calls == 0


def test_resume_keeps_token_count(target):
    snap = {"turns": 1, "input_tokens": 399_990, "output_tokens": 10, "trace": [], "history": []}
    model = ScriptModel([R(REPORT)])
    result = investigate(WARNING, ReadOnlyTools(target), model, Limits(), clock=Clock(),
                         sleep=lambda s: None, resume=snap)
    assert result.stop_reason is StopReason.TOKEN_LIMIT
    assert model.calls == 0


def test_resume_keeps_elapsed_time(target):
    clock = Clock()
    snap = {"turns": 1, "elapsed_s": 600.0, "trace": [], "history": []}
    model = ScriptModel([R(REPORT)])
    result = investigate(WARNING, ReadOnlyTools(target), model, Limits(max_seconds=600.0), clock=clock,
                         sleep=lambda s: None, resume=snap)
    assert result.stop_reason is StopReason.TIME_LIMIT
    assert model.calls == 0


def test_repeated_call_count_survives_a_restart(target):
    snaps = []
    crashing = ScriptModel([R(LIST), R(LIST), Crash("stopped")])
    with pytest.raises(Crash):
        investigate(WARNING, ReadOnlyTools(target), crashing, Limits(), clock=Clock(),
                    sleep=lambda s: None, checkpoint=snaps.append)
    model = ScriptModel([R(LIST)])
    result = investigate(WARNING, ReadOnlyTools(target), model, Limits(), clock=Clock(),
                         sleep=lambda s: None, resume=json.loads(json.dumps(snaps[-1])))
    # The third identical call stops the run, even though the first two were before the restart.
    assert result.stop_reason is StopReason.REPEATED_ACTION


def test_checkpoint_is_taken_once_per_completed_turn(target):
    snaps = []
    investigate(WARNING, ReadOnlyTools(target), ScriptModel([R(LIST), R(READ), R(REPORT)]), Limits(),
                clock=Clock(), sleep=lambda s: None, checkpoint=snaps.append)
    # Taken before each model call after the first. The terminal report is not checkpointed.
    assert [s["turns"] for s in snaps] == [1, 2]


# --- run folder --------------------------------------------------------------------------

class FakeScanner:
    name = "fake"

    def __init__(self):
        self.calls = 0

    def run(self, target, timeout):
        self.calls += 1
        return ScanResult(
            scanner="fake", status="ok", version="1.0", duration_seconds=0.25,
            findings=[Finding(scanner="fake", rule_id="R1", severity="HIGH", kind="credential_access",
                              message="reads ssh key", file="SKILL.md", line=1)],
            coverage=Coverage(scanned=["SKILL.md"], gaps=[Gap(item="hooks", reason="not read")], complete=True),
        )


def _check(target, run_dir, model, scanner, agent=None, **kw):
    return run_mod.run_check(
        target, scanner=scanner, model=model, model_name="claude-haiku-5-5", limits=Limits(),
        agent=agent or load_agent_prompt(), run_dir=RunDir(run_dir),
        clock=Clock(), sleep=lambda s: None, **kw,
    )


def _log_types(run_dir):
    lines = (run_dir / "run.log.jsonl").read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines]


def test_interrupted_check_continues_from_the_last_turn_without_rescanning(target, tmp_path):
    run_dir = tmp_path / "run"
    scanner = FakeScanner()
    with pytest.raises(Crash):
        _check(target, run_dir, ScriptModel([R(READ), Crash("stopped")]), scanner)

    state = json.loads((run_dir / "state.json").read_text(encoding="utf-8"))
    assert state["steps"]["scan"]["status"] == "done"
    assert state["steps"]["investigate"]["status"] == "running"
    assert state["agent"]["turns"] == 1
    assert (run_dir / "agent" / "turn-001.json").is_file()

    model = ScriptModel([R(REPORT)])
    report = _check(target, run_dir, model, scanner)

    assert scanner.calls == 1, "the scan is done and must not run again"
    assert model.calls == 1, "only the turn that was not finished calls the model"
    assert report["investigation"]["turns"] == 2
    assert report["investigation"]["status"] == "completed"
    assert report["after"] in ("Không nên cài", "Cần xem kỹ", "Chưa đủ thông tin", "Chưa thấy vấn đề trong phần đã quét")

    events = _log_types(run_dir)
    types = [e["type"] for e in events]
    assert types.count("run.created") == 1
    resumed = [e for e in events if e["type"] == "run.resumed"]
    assert resumed and resumed[0]["data"] == {"from_step": "investigate", "from_turn": 1}
    skipped = [e for e in events if e["type"] == "step.finished" and e["data"]["status"] == "skipped"]
    assert [e["data"]["step"] for e in skipped] == ["scan"]
    assert types[-1] == "run.finished"
    assert [e["seq"] for e in events] == list(range(len(events)))


def test_finished_check_is_read_back_without_any_call(target, tmp_path):
    run_dir = tmp_path / "run"
    scanner = FakeScanner()
    first = _check(target, run_dir, ScriptModel([R(REPORT)]), scanner)

    class NoCall:
        def ask(self, *a, **k):
            raise AssertionError("a finished run must not call the model")

    again = _check(target, run_dir, NoCall(), scanner)
    assert again == first
    assert scanner.calls == 1


def test_folder_made_for_another_model_is_refused(target, tmp_path):
    run_dir = tmp_path / "run"
    _check(target, run_dir, ScriptModel([R(REPORT)]), FakeScanner())
    with pytest.raises(RunMismatch, match="model"):
        run_mod.run_check(target, scanner=FakeScanner(), model=ScriptModel([]), model_name="claude-sonnet-5-6",
                    limits=Limits(), agent=load_agent_prompt(), run_dir=RunDir(run_dir),
                    clock=Clock(), sleep=lambda s: None)


def test_changed_target_is_refused(target, tmp_path):
    run_dir = tmp_path / "run"
    _check(target, run_dir, ScriptModel([R(REPORT)]), FakeScanner())
    (target / "SKILL.md").write_text("changed\n", encoding="utf-8")
    with pytest.raises(RunMismatch, match="target_digest"):
        _check(target, run_dir, ScriptModel([]), FakeScanner())


def test_target_digest_covers_content_and_skips_git(target):
    before = target_digest(target)
    (target / ".git").mkdir()
    (target / ".git" / "HEAD").write_text("ref\n", encoding="utf-8")
    assert target_digest(target) == before
    (target / "SKILL.md").write_text("line one\nline TWO\n", encoding="utf-8")
    assert target_digest(target) != before


def test_scan_round_trips_through_its_saved_form():
    scan = FakeScanner().run(None, 1)
    back = S.scan_from_dict(json.loads(json.dumps(S.scan_to_dict(scan))))
    assert back == scan


def test_command_line_with_run_dir_resumes(target, tmp_path, monkeypatch, capsys):
    run_dir = tmp_path / "cli-run"
    monkeypatch.setattr(run_mod, "SkillSpectorScanner", FakeScanner)
    replies = [[R(READ), Crash("stopped")], [R(REPORT)]]

    class FakeCli(ScriptModel):
        def __init__(self, **kwargs):
            super().__init__(replies.pop(0))

        def provenance(self):
            return {"model_requested": "claude-haiku-5-5"}

    monkeypatch.setattr(run_mod, "ClaudeCli", FakeCli)
    argv = ["--target", str(target), "--run-dir", str(run_dir)]
    with pytest.raises(Crash):
        run_mod.main(argv)
    assert run_mod.main(argv) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["investigation"]["turns"] == 2
    assert out["investigation"]["status"] == "completed"


def test_folder_cut_off_during_creation_is_treated_as_new(target, tmp_path):
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    # State written, plan not yet: the folder must count as new, so a fresh check starts cleanly.
    (run_dir / "state.json").write_text("{}", encoding="utf-8")
    assert not RunDir(run_dir).exists()
    report = _check(target, run_dir, ScriptModel([R(REPORT)]), FakeScanner())
    assert report["investigation"]["status"] == "completed"


def test_replace_succeeds_after_two_permission_errors(tmp_path, monkeypatch):
    target_file = tmp_path / "state.json"
    S.write_json_atomic(target_file, {"v": 1})
    waits = []
    monkeypatch.setattr(S, "_sleep", waits.append)
    real_replace = S.os.replace
    calls = {"n": 0}

    def flaky(src, dst):
        calls["n"] += 1
        if calls["n"] <= 2:
            raise PermissionError(5, "Access is denied")
        return real_replace(src, dst)

    monkeypatch.setattr(S.os, "replace", flaky)
    S.write_json_atomic(target_file, {"v": 2})
    assert json.loads(target_file.read_text(encoding="utf-8")) == {"v": 2}
    assert calls["n"] == 3
    assert waits == [0.05, 0.1]


def test_replace_that_never_succeeds_raises_and_keeps_the_old_file(tmp_path, monkeypatch):
    target_file = tmp_path / "state.json"
    S.write_json_atomic(target_file, {"v": 1})
    waits = []
    monkeypatch.setattr(S, "_sleep", waits.append)

    def locked(src, dst):
        raise PermissionError(5, "Access is denied")

    monkeypatch.setattr(S.os, "replace", locked)
    with pytest.raises(S.RunStoreError, match="state.json is locked"):
        S.write_json_atomic(target_file, {"v": 2})
    assert sum(waits) <= 2.0
    assert json.loads(target_file.read_text(encoding="utf-8")) == {"v": 1}


def test_plan_records_limits_and_scanner_version(target, tmp_path):
    run_dir = tmp_path / "run"
    _check(target, run_dir, ScriptModel([R(REPORT)]), FakeScanner())
    plan = json.loads((run_dir / "plan.json").read_text(encoding="utf-8"))
    assert plan["limits"]["max_turns"] == Limits().max_turns
    assert plan["scanner_version"] == "1.0"
