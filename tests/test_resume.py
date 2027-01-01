"""A check cut off by the app closing, then continued. Each case really ends a child process (tests/resume_world.py),
starts the API on what it left, and presses resume."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from apps.api.main import create_app
from core.workflow import resume as resume_mod
from core.workflow.resume import current_events
from tests.resume_world import COMMIT, FAKE_KEY, KILLED, RUN, URL, World

ROOT = Path(__file__).resolve().parents[1]
RESUME = f"/api/runs/{RUN}/resume"


def kill(folder, point, **opts):
    proc = subprocess.run([sys.executable, "-m", "tests.resume_world", str(folder), point, json.dumps(opts)],
                          cwd=ROOT, env={**os.environ, "SN_TEST_OFFLINE": "1"}, capture_output=True, text=True,
                          timeout=90)
    assert proc.returncode == KILLED, proc.stderr


def restart(world, monkeypatch):
    """The API as it starts after the app was closed. Resuming runs the check in this process."""
    monkeypatch.setenv("SILVERNEEDLE_RUNS", str(world.runs))
    return TestClient(create_app(world.store(), start=world.run))


def events_of(world):
    return world.store().run_events(RUN)


def data(world, type):
    return [e.data for e in events_of(world) if e.type == type]


def label(world):
    return data(world, "verdict.decided")[-1]["label"]


def findings(world):
    return sorted((d["scanner"], d["rule_id"], d["file"], d["line"], d["severity"])
                  for e in current_events(events_of(world)) if e.type == "finding.added" for d in [e.data])


@pytest.fixture
def uninterrupted(tmp_path):
    world = World(tmp_path / "whole")
    world.folder.mkdir()
    world.start()
    return world


@pytest.mark.parametrize("point, from_step", [
    ("fetch", "fetch"), ("scan", "scan"), ("worker", "investigate"), ("trust", "trust"), ("guide", "guide")])
def test_closed_at_any_step_then_continued_ends_like_an_uninterrupted_run(
        tmp_path, monkeypatch, uninterrupted, point, from_step):
    folder = tmp_path / "cut"
    folder.mkdir()
    kill(folder, point)
    world = World(folder)
    with restart(world, monkeypatch) as client:
        snap = client.get(f"/api/runs/{RUN}").json()
        assert (snap["status"], snap["interrupted"], snap["resumable"]) == ("failed", True, True)
        before = len(events_of(world))
        assert client.post(RESUME).status_code == 202
    after = events_of(world)[before:]
    assert after[0].type == "run.resumed" and after[0].data["from_step"] == from_step
    assert after[-1].type == "run.finished" and after[-1].data["status"] == "done"
    # Same label, the same findings once each, and the same model replies paid for in total.
    assert label(world) == label(uninterrupted)
    assert findings(world) == findings(uninterrupted)
    assert len(data(world, "model.called")) == len(data(uninterrupted, "model.called")) == 6
    assert len(data(world, "verdict.decided")) == 1
    # A finished step is not written again.
    order = ["fetch", "scan", "investigate", "verdict", "trust", "guide"]
    redone = {e.data["step"] for e in after if e.type == "step.started"}
    assert redone == set(order[order.index(from_step):])
    # The same commit is downloaded, by name, once the first download was recorded.
    if point != "fetch":
        assert world.fetched_urls == [f"{URL}/tree/{COMMIT}"]
    assert not (world.runs / RUN / "state.json").exists()
    assert not (world.runs / RUN / "source").exists()


def test_workers_that_ended_are_not_asked_again_and_the_budget_is_kept(tmp_path, monkeypatch):
    kill(tmp_path, "worker")
    world = World(tmp_path)
    calls_before = len(world.calls())
    with restart(world, monkeypatch) as client:
        assert client.post(RESUME).status_code == 202
    later = world.calls()[calls_before:]
    # Worker 1 had ended. Workers 2 and 3 go on from the turn they saved: the file is already in the prompt.
    assert sorted((c["worker"], c["saw_file"]) for c in later) == [(2, True), (3, True)]
    assert {(b.turns, b.tokens) for b in world.budgets} == {(6, 60)}
    assert sorted(d["worker"] for d in data(world, "worker.finished")) == [1, 1, 2, 3]  # 1 again, as it ended
    assert len(data(world, "finding.raised")) == 3


def test_a_rerun_already_started_is_continued_and_never_repeated(tmp_path, monkeypatch):
    opts = {"locations": 1, "max_turns": 1}
    kill(tmp_path, "rerun", **opts)
    world = World(tmp_path, **opts)
    calls_before = len(world.calls())
    with restart(world, monkeypatch) as client:
        assert client.post(RESUME).status_code == 202
    later = world.calls()[calls_before:]
    assert [(c["max_turns"], c["saw_file"]) for c in later] == [(2, True)]
    assert len(data(world, "plan.replanned")) == 1
    assert data(world, "worker.finished")[-1]["status"] == "completed"


@pytest.mark.parametrize("times_out_again", [False, True])
def test_a_scanner_rerun_started_before_the_app_closed_is_not_given_a_third_time(tmp_path, monkeypatch, times_out_again):
    kill(tmp_path, "scan-rerun", slow_scanner="once")
    world = World(tmp_path, slow_scanner="twice" if times_out_again else "")
    with restart(world, monkeypatch) as client:
        assert client.post(RESUME).status_code == 202
    assert world.scan_timeouts == [600.0]  # one run with the doubled time, and no further one
    assert len(data(world, "plan.replanned")) == 1
    assert data(world, "run.finished")[-1]["status"] == "done"
    assert (label(world) == "Chưa đủ thông tin") is times_out_again


def test_no_key_is_kept_and_the_new_download_is_masked_before_an_agent_reads_it(tmp_path, monkeypatch):
    kill(tmp_path, "worker", secret=True)
    state = (tmp_path / "runs" / RUN / "state.json").read_text(encoding="utf-8")
    assert FAKE_KEY not in state
    world = World(tmp_path, secret=True)
    seen = []
    real = world.investigator

    def reading(warning, source, trace, observer):
        seen.append((source / "KEY.md").read_text(encoding="utf-8"))
        return real(warning, source, trace, observer)

    world.investigator = reading
    with restart(world, monkeypatch) as client:
        assert client.post(RESUME).status_code == 202
    assert seen and all(FAKE_KEY not in text for text in seen)
    assert not any(c["secret_in_prompt"] for c in world.calls())
    assert FAKE_KEY not in json.dumps([e.data for e in events_of(world)])


def test_stop_works_on_a_continued_run(tmp_path, monkeypatch):
    kill(tmp_path, "worker")
    world = World(tmp_path)
    store = world.store()

    def stops(warning, source, trace, observer):
        store.stop_run(RUN, "bạn đã dừng lượt này")
        observer.em.check_stop()

    world.investigator = stops
    with restart(world, monkeypatch) as client:
        assert client.post(RESUME).status_code == 202
    assert events_of(world)[-1].data["status"] == "stopped"
    assert not data(world, "verdict.decided")
    assert not (world.runs / RUN / "state.json").exists()


def test_a_folder_link_is_downloaded_again_at_the_same_commit_and_folder():
    sha = "f" * 40
    assert resume_mod.pinned_url("https://github.com/o/r/tree/main/a/b", sha) == f"https://github.com/o/r/tree/{sha}/a/b"
    assert resume_mod.pinned_url("https://github.com/o/r.git", sha) == f"https://github.com/o/r/tree/{sha}"


def test_pressing_resume_twice_starts_one(tmp_path, monkeypatch):
    kill(tmp_path, "scan")
    world = World(tmp_path)
    started = []
    monkeypatch.setenv("SILVERNEEDLE_RUNS", str(world.runs))
    with TestClient(create_app(world.store(), start=lambda store, ref: started.append(ref))) as client:
        assert client.post(RESUME).status_code == 202
        assert client.post(RESUME).status_code == 409
    assert len(started) == 1 and len(data(world, "run.resumed")) == 1


def test_resume_from_another_site_is_refused(tmp_path, monkeypatch):
    kill(tmp_path, "scan")
    world = World(tmp_path)
    with restart(world, monkeypatch) as client:
        assert client.post(RESUME, headers={"Origin": "https://evil.example"}).status_code == 403
    assert not data(world, "run.resumed")


@pytest.mark.parametrize("change", ["no-state", "agent", "model"])
def test_a_run_without_usable_state_cannot_be_continued(tmp_path, monkeypatch, change):
    kill(tmp_path, "scan")
    world = World(tmp_path)
    if change == "no-state":
        (world.runs / RUN / "state.json").unlink()
    elif change == "agent":
        path = world.runs / RUN / "state.json"
        state = json.loads(path.read_text(encoding="utf-8"))
        state["agent"]["sha256"] = "0" * 64
        path.write_text(json.dumps(state), encoding="utf-8")
    else:
        monkeypatch.setattr(resume_mod, "DEFAULT_MODEL", "another-model")
    with restart(world, monkeypatch) as client:
        snap = client.get(f"/api/runs/{RUN}").json()
        assert snap["interrupted"] and not snap["resumable"] and "quét lại" in snap["resume_blocked"]
        response = client.post(RESUME)
    assert response.status_code == 409 and "quét lại" in response.json()["detail"]
    assert not data(world, "run.resumed")


def test_a_run_the_user_stopped_or_that_finished_cannot_be_continued(tmp_path, monkeypatch):
    world = World(tmp_path)
    world.start()
    with restart(world, monkeypatch) as client:
        assert client.get(f"/api/runs/{RUN}").json()["interrupted"] is False
        assert client.post(RESUME).status_code == 409
        assert client.post("/api/runs/missing/resume").status_code == 404


def test_a_commit_that_cannot_be_downloaded_again_says_so(tmp_path, monkeypatch):
    from core.workflow.fetch import FetchError

    kill(tmp_path, "worker")
    world = World(tmp_path)

    def gone(url, dest):
        raise FetchError("git không tải được repo")

    world.fetch = gone
    with restart(world, monkeypatch) as client:
        assert client.post(RESUME).status_code == 202
    end = data(world, "run.finished")[-1]
    assert end["status"] == "failed" and "không tải lại được đúng commit đã quét" in end["reason"]
