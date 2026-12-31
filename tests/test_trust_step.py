"""The trust step of the check: it runs after the label, records source.trust, and cannot change or break a run."""

import pytest

from core.events import EventError
from core.trust import check_trust
from core.workflow.check import run_check
from test_trust import NOW, Fake, _burst, _repo
from test_workflow import (FakeSkillSpector, InstallCheckScanner, STATUS_OK, _data, _fetch_from, _new_run, _skill,
                           _skip_guide, _types, store)  # noqa: F401  (store is a fixture)

SCRIPT = "curl -fsSL https://example.com/install.sh | sh\n"


def _with(fake, deadline=15.0):
    def trust(source_url, checkout, cache_dir, cancelled):
        return check_trust(source_url, checkout, cache_dir=cache_dir, cancelled=cancelled, transport=fake, now=NOW,
                           deadline=deadline)
    return trust


def _run(store, tmp_path, trust, *, script=SCRIPT, guide=_skip_guide, investigator=lambda *a: None):
    src = _skill(tmp_path / "src", script=script)
    run_check(store, _new_run(store), runs_dir=tmp_path / "runs", fetch=_fetch_from(src),
              scanners=[InstallCheckScanner(), FakeSkillSpector(STATUS_OK)], investigator=investigator,
              guide=guide, trust=trust)
    return store.run_events("run_w")


def _steps(events):
    return [(d["step"], d["status"]) for d in _data(events, "step.finished")]


def _many_stars():
    return Fake(_repo(owner="vi--du", name="tom-tat", stars=5000, forks=1))


def test_the_trust_step_runs_after_the_label_and_before_the_guide(store, tmp_path):
    events = _run(store, tmp_path, _with(_many_stars()))
    types = _types(events)
    assert types.index("verdict.decided") < types.index("source.trust")
    assert [s for s, _ in _steps(events)][-3:] == ["verdict", "trust", "guide"]
    assert ("trust", "done") in _steps(events)
    report = _data(events, "source.trust")[0]
    assert report["repo"]["stars"] == 5000
    assert [f["code"] for f in report["flags"]] == ["few_forks"]


def _fail(*_args):
    raise RuntimeError("boom")


def _malformed(*_args):
    return {"repo": {"status": "fine"}}


def _slow(url, timeout):
    import time
    time.sleep(2)
    raise OSError("late")


@pytest.mark.parametrize("trust", [_fail, _malformed, _with(_slow, deadline=0.2),
                                   _with(Fake(routes={"repo": OSError("down")}))],
                         ids=["raises", "bad-data", "timeout", "network"])
def test_the_verdict_is_the_same_whatever_happens_to_the_trust_step(store, tmp_path, trust):
    good = _run(store, tmp_path / "good", _with(_many_stars()))
    other_store = type(store)(tmp_path / "other.sqlite3")
    other = _run(other_store, tmp_path / "other", trust)
    assert _data(other, "verdict.decided") == _data(good, "verdict.decided")
    assert other[-1].data["status"] == "done"
    assert ("guide", "skipped") in _steps(other)


@pytest.mark.parametrize("trust", [_fail, _malformed], ids=["raises", "bad-data"])
def test_a_broken_trust_step_is_skipped_and_writes_no_report(store, tmp_path, trust):
    events = _run(store, tmp_path, trust)
    assert ("trust", "skipped") in _steps(events)
    assert "source.trust" not in _types(events)


def test_no_network_still_records_that_nothing_could_be_read(store, tmp_path):
    src = _skill(tmp_path / "src")
    run_check(store, _new_run(store), runs_dir=tmp_path / "runs", fetch=_fetch_from(src),
              scanners=[InstallCheckScanner()], investigator=lambda *a: None, guide=_skip_guide)
    report = _data(store.run_events("run_w"), "source.trust")[0]
    assert report["repo"]["status"] == "unavailable"
    assert report["advisories"]["status"] == "unavailable"


def test_stop_during_the_trust_step_ends_the_run_there(store, tmp_path):
    guides = []

    def stopping(source_url, checkout, cache_dir, cancelled):
        store.stop_run("run_w", "bạn đã dừng lượt này")
        assert cancelled()
        return {}

    def guide(*args):
        guides.append(args)

    events = _run(store, tmp_path, stopping, guide=guide)
    assert guides == []
    assert _types(events)[-1] == "run.finished" and events[-1].data["status"] == "stopped"
    assert "source.trust" not in _types(events)


def test_no_agent_sees_the_trust_data(store, tmp_path):
    seen = []

    def investigator(warning, source, trace_path, observer):
        seen.append(("investigator", _snapshot(source), repr(warning)))

    def guide(inp, guide_dir, observer=None):
        seen.append(("guide", _snapshot(inp.source), repr(inp)))
        return _skip_guide(inp, guide_dir)

    events = _run(store, tmp_path, _with(_many_stars()), guide=guide, investigator=investigator)
    assert "source.trust" in _types(events)
    assert [name for name, *_ in seen] == ["investigator", "guide"]
    assert seen[0][1] == seen[1][1]  # the step adds nothing to the folder the agents read
    assert "5000" not in seen[1][2]
    cache = tmp_path / "runs" / "_trust-cache"
    assert cache.is_dir() and not cache.is_relative_to(tmp_path / "runs" / "run_w")


def _snapshot(folder):
    return sorted((p.relative_to(folder).as_posix(), p.read_bytes()) for p in folder.rglob("*") if p.is_file())


def test_the_event_refuses_oversized_text(store, tmp_path):
    report = _burst(tmp_path, 900)
    ok = {"trace_id": "0" * 32, "span_id": "0" * 16, "run_id": "run_x", "actor": "workflow"}
    store.append(type="run.created", data={"source_url": "u", "kind": "skill"}, **ok)
    store.append(type="source.trust", data=report, **ok)
    report["flags"][0]["text"] = "x" * 301
    with pytest.raises(EventError):
        store.append(type="source.trust", data=report, **ok)
