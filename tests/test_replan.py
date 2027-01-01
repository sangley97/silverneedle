"""One rerun with a doubled limit: a scanner that timed out, a worker out of turns or time.
No network and no claude CLI: the scanners, the workers and the models are fakes."""

import sys
import threading
import time
from dataclasses import replace

import pytest

from core.harness.loop import Investigation, Mode, StopReason
from core.scanners.base import STATUS_OK, STATUS_TIMEOUT, Coverage, ScanResult, run_command
from core.workflow import check as check_mod
from core.workflow.check import run_check
from tests.test_workflow import _data, _fetch_from, _skip_guide
from tests.test_workflow_split import REPORT, Model, Scanner, done, new_run, run, source_of, store  # noqa: F401


NOTHING_SEEN = "Chưa thấy vấn đề trong phần đã quét"


def stopped_by(reason, warning):
    return Investigation(warning=warning, mode=Mode.EXECUTE, stop_reason=reason, turns=20)


class SlowScanner(Scanner):
    """Times out on the first run. The second run does what `second` says."""

    def __init__(self, second=None, **kwargs):
        super().__init__(1, **kwargs)
        self.timeouts, self.second = [], second

    def run(self, target, timeout, cancelled=None):
        self.timeouts.append(timeout)
        if len(self.timeouts) == 1:
            return ScanResult(scanner=self.name, status=STATUS_TIMEOUT, version="1", error="timed out",
                              coverage=Coverage())
        if self.second:
            return self.second(target, timeout, cancelled)
        return super().run(target, timeout, cancelled)


def label(events):
    return _data(events, "verdict.decided")[0]["label"]


def test_a_timed_out_scanner_runs_again_with_twice_the_time_and_only_that_run_counts(store, tmp_path):
    scanner = SlowScanner()
    events = run(store, tmp_path, scanner, done)
    assert scanner.timeouts == [300.0, 600.0]
    assert _data(events, "plan.replanned") == [{"step": "scan", "scanner": "skillspector", "worker": None,
                                                "reason": "timeout", "limit": "scan_timeout",
                                                "old_limit": 300.0, "new_limit": 600.0}]
    assert [d["status"] for d in _data(events, "scanner.finished")] == [STATUS_OK]
    types = [e.type for e in events]
    assert types.index("plan.replanned") < types.index("scanner.finished")
    assert label(events) == NOTHING_SEEN  # without the rerun it would be "Chưa đủ thông tin"


def test_a_scanner_that_times_out_twice_is_not_run_a_third_time(store, tmp_path):
    def again(target, timeout, cancelled):
        return ScanResult(scanner="skillspector", status=STATUS_TIMEOUT, version="1", error="timed out",
                          coverage=Coverage())

    scanner = SlowScanner(second=again)
    events = run(store, tmp_path, scanner, done)
    assert len(scanner.timeouts) == 2 and len(_data(events, "plan.replanned")) == 1
    assert label(events) == "Chưa đủ thông tin"


def test_reruns_start_after_every_scanner_ran_once(store, tmp_path):
    order = []

    class Noted(Scanner):
        name = "gitleaks"

        def run(self, target, timeout, cancelled=None):
            order.append(self.name)
            return super().run(target, timeout, cancelled)

    slow = SlowScanner(second=lambda *a: order.append("rerun") or Scanner(0).run(None, 1))
    run_check(store, new_run(store), runs_dir=tmp_path / "runs", fetch=_fetch_from(source_of(tmp_path)),
              scanners=[slow, Noted(0)], investigator=done, guide=_skip_guide, summarizer=lambda *a: None)
    assert order == ["gitleaks", "rerun"]


def test_stop_during_a_scanner_rerun_kills_it_and_ends_the_run(store, tmp_path):
    seen = []

    def sleep_for_long(target, timeout, cancelled):
        threading.Timer(0.5, lambda: store.stop_run("run_s", "bạn đã dừng lượt này")).start()
        out = run_command([sys.executable, "-c", "import time; time.sleep(60)"], timeout=timeout, cancelled=cancelled)
        seen.append(out.cancelled)
        return ScanResult(scanner="skillspector", status="error", version="1", error="stopped", coverage=Coverage())

    started = time.monotonic()
    events = run(store, tmp_path, SlowScanner(second=sleep_for_long), done)
    assert seen == [True] and time.monotonic() - started < 30
    assert events[-1].type == "run.finished" and events[-1].data["status"] == "stopped"
    assert _data(events, "plan.replanned") and not _data(events, "verdict.decided")


def test_stop_before_the_rerun_writes_no_replan(store, tmp_path):
    class StopsFirst(Scanner):
        calls = 0

        def run(self, target, timeout, cancelled=None):
            self.calls += 1
            store.stop_run("run_s", "bạn đã dừng lượt này")
            return ScanResult(scanner=self.name, status=STATUS_TIMEOUT, version="1", coverage=Coverage())

    scanner = StopsFirst(1)
    events = run(store, tmp_path, scanner, done)
    assert scanner.calls == 1 and not _data(events, "plan.replanned")


@pytest.mark.parametrize("reason, key, old", [(StopReason.MAX_TURNS, "max_turns", 20),
                                              (StopReason.TIME_LIMIT, "max_seconds", 600.0)])
def test_a_worker_out_of_room_runs_again_once_with_that_limit_doubled(store, tmp_path, reason, key, old):
    limits = []

    def investigator(warning, source, trace, observer):
        limits.append(observer.limits)
        return stopped_by(reason, warning) if len(limits) == 1 else done(warning, source, trace, observer)

    events = run(store, tmp_path, Scanner(1), investigator)
    assert limits[1] == replace(limits[0], **{key: old * 2})
    assert _data(events, "plan.replanned") == [{
        "step": "investigate", "scanner": None, "worker": 1, "reason": reason.value, "limit": key,
        "old_limit": old, "new_limit": old * 2}]
    assert [d["status"] for d in _data(events, "worker.finished")] == ["completed"]
    assert [d["stop_reason"] for d in _data(events, "agent.finished")] == ["completed"]
    assert not _data(events, "handoff.requested")
    assert label(events) == NOTHING_SEEN


def test_a_rerun_that_still_does_not_finish_ends_as_before(store, tmp_path):
    calls = []

    def investigator(warning, source, trace, observer):
        calls.append(1)
        return stopped_by(StopReason.MAX_TURNS, warning)

    events = run(store, tmp_path, Scanner(1), investigator)
    assert len(calls) == 2
    assert [d["stop_reason"] for d in _data(events, "worker.finished")] == ["max_turns"]
    assert len(_data(events, "handoff.requested")) == 1
    assert label(events) == "Chưa đủ thông tin"


@pytest.mark.parametrize("reason", [r for r in StopReason
                                    if r not in (StopReason.MAX_TURNS, StopReason.TIME_LIMIT)])
def test_no_other_stop_is_replanned(store, tmp_path, reason):
    calls = []

    def investigator(warning, source, trace, observer):
        calls.append(1)
        return stopped_by(reason, warning)

    events = run(store, tmp_path, Scanner(1), investigator)
    assert len(calls) == 1 and not _data(events, "plan.replanned")


def test_no_rerun_when_the_shared_budget_is_spent(store, tmp_path):
    calls = []

    def investigator(warning, source, trace, observer):
        calls.append(1)
        observer.budget.charge(check_mod.BUDGET_MAX_TURNS, 0, None)
        return stopped_by(StopReason.TIME_LIMIT, warning)

    events = run(store, tmp_path, Scanner(1), investigator)
    assert len(calls) == 1 and not _data(events, "plan.replanned")


def test_the_rerun_is_charged_to_the_same_budget(store, tmp_path):
    budgets = []

    def investigator(warning, source, trace, observer):
        budgets.append(observer.budget)
        if len(budgets) == 1:
            return stopped_by(StopReason.TIME_LIMIT, warning)
        return check_mod.run_investigation(warning, source, trace, observer, Model(REPORT, tokens=7))

    run(store, tmp_path, Scanner(1), investigator)
    assert budgets[0] is budgets[1]
    assert (budgets[1].turns, budgets[1].tokens) == (1, 7)


def test_stop_during_a_worker_rerun_makes_no_further_model_call(store, tmp_path):
    model = Model(REPORT, on_call=lambda: store.stop_run("run_s", "bạn đã dừng lượt này"))
    calls = []

    def investigator(warning, source, trace, observer):
        calls.append(1)
        if len(calls) == 1:
            return stopped_by(StopReason.MAX_TURNS, warning)
        observer.wrap_model(model).ask("p", "s", 1.0)  # the user presses Stop while this call is in flight
        observer.wrap_model(model).ask("p", "s", 1.0)  # never reached
        raise AssertionError("a stopped run went on")

    events = run(store, tmp_path, Scanner(1), investigator)
    assert model.gauge.calls == 1
    assert events[-1].type == "run.finished" and events[-1].data["status"] == "stopped"
    assert _data(events, "plan.replanned") and not _data(events, "verdict.decided")
    assert not _data(events, "worker.finished")
