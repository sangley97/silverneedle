"""Gitleaks adapter. Every key here is fake and is assembled while the test runs.

The tests marked `real` run the Gitleaks program and are skipped when it is not installed: set
SILVERNEEDLE_GITLEAKS_BIN, or run start-windows.cmd once.
"""

import json
import os
import random
import shutil
import string
import subprocess
import tempfile
from pathlib import Path

import pytest

from core.harness.run import pick_warning
from core.harness.tools import ReadOnlyTools
from core.qa.run import QaJob, run_question
from core.scanners import gitleaks as gl
from core.scanners.base import KIND_EXPOSED_SECRET, STATUS_ERROR, STATUS_OK, CommandOutput, Finding
from core.scanners.gitleaks import FAILED_SENTENCE, NOT_FOUND_SENTENCE, GitleaksScanner, mask_secrets
from core.verdict import Label, decide
from core.verdict.verdict import explain_note
from core.workflow.check import default_scanners

ROOT = Path(__file__).resolve().parent.parent


def _binary():
    local = ROOT / ".gitleaks" / ("gitleaks.exe" if os.name == "nt" else "gitleaks")
    for candidate in (os.environ.get(gl.BIN_ENV), str(local), shutil.which("gitleaks")):
        if candidate and Path(candidate).is_file():
            return candidate
    return None


real = pytest.mark.skipif(_binary() is None, reason="gitleaks is not installed")


def fake_key(seed=1):
    rng = random.Random(seed)
    return "gh" + "p_" + "".join(rng.choice(string.ascii_letters + string.digits) for _ in range(36))


def _write(root, rel, text):
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode("utf-8"))


def _scan(root, binary=None):
    return GitleaksScanner(binary or _binary()).run(root, timeout=120)


def _rows(result):
    return [(f.rule_id, f.severity, f.kind, f.file, f.line) for f in result.findings]


# --- the real program ------------------------------------------------------------------------


@real
def test_a_key_is_reported_with_type_file_and_line_and_no_value(tmp_path):
    key = fake_key()
    _write(tmp_path, "src/a.py", f'# x\ntoken = "{key}"\n')
    result = _scan(tmp_path)
    assert result.status == STATUS_OK and result.coverage.complete is True
    assert _rows(result) == [("github-pat", "MEDIUM", KIND_EXPOSED_SECRET, "src/a.py", 2)]
    assert result.version == "8.30.1"
    assert key not in repr(result)
    assert decide([result]).label is Label.NO_ISSUES_SEEN


@real
def test_a_gitleaksignore_in_the_repo_does_not_hide_the_key(tmp_path):
    key = fake_key()
    _write(tmp_path, "a.py", f'token = "{key}"\n')
    _write(tmp_path, ".gitleaksignore", "a.py:github-pat:1\n")
    _write(tmp_path, "sub/.GitLeaksIgnore", "a.py:github-pat:1\n")
    # The trap this adapter avoids: Gitleaks reads the ignore file of the folder it scans.
    report = tmp_path.parent / "naive.json"
    subprocess.run(
        [_binary(), "dir", ".", "--gitleaks-ignore-path", str(tmp_path.parent / "no-such"), "--exit-code", "0",
         "--redact=100", "-f", "json", "-r", str(report)],
        cwd=tmp_path, capture_output=True, check=True, stdin=subprocess.DEVNULL,
    )
    assert json.loads(report.read_text(encoding="utf-8")) == []
    result = _scan(tmp_path)
    assert [(f.file, f.line) for f in result.findings] == [("a.py", 1)]
    assert (tmp_path / ".gitleaksignore").is_file()  # the scanned folder is not changed


@real
def test_a_key_written_inside_the_ignore_file_is_reported_under_its_own_name(tmp_path):
    _write(tmp_path, ".gitleaksignore", f'token = "{fake_key()}"\n')
    assert [(f.file, f.line) for f in _scan(tmp_path).findings] == [(".gitleaksignore", 1)]


@real
def test_allow_comment_and_repo_config_do_not_hide_the_key(tmp_path):
    _write(tmp_path, "a.py", f'token = "{fake_key()}"  # gitleaks:' + "allow\n")
    _write(tmp_path, ".gitleaks.toml", "[allowlist]\npaths = ['''.*''']\n")
    _write(tmp_path, "osv-scanner.toml", "x = 1\n")
    assert [(f.file, f.line) for f in _scan(tmp_path).findings] == [("a.py", 1)]


@real
def test_a_folder_without_keys_has_no_findings(tmp_path):
    _write(tmp_path, "SKILL.md", "# Clean\nSet GITHUB_TOKEN in your environment.\n")
    result = _scan(tmp_path)
    assert result.findings == [] and result.coverage.complete is True
    assert result.coverage.scanned == ["SKILL.md"]


@real
def test_nothing_is_left_in_the_temp_folder(tmp_path, monkeypatch):
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(work))
    _write(tmp_path / "repo", "a.py", f'token = "{fake_key()}"\n')
    assert _scan(tmp_path / "repo").findings
    assert list(work.iterdir()) == []


# --- the command and failures, without the program -------------------------------------------


def _fake_run(monkeypatch, report="[]", returncode=0, stderr="", **output):
    calls = []

    def run_command(args, timeout, cwd=None, cancelled=None):
        calls.append({"args": args, "cwd": cwd, "files": []})
        if args[1] == "version":
            return CommandOutput(0, "8.30.1\n", "", 0.0)
        target = Path(args[2])
        calls[-1]["files"] = sorted(p.relative_to(target).as_posix() for p in target.rglob("*") if p.is_file())
        config = Path(args[args.index("--config") + 1])
        calls[-1]["config"] = config.read_text(encoding="utf-8")
        ignore = Path(args[args.index("--gitleaks-ignore-path") + 1])
        calls[-1]["ignore"] = list(ignore.iterdir())
        if report is not None:
            body = report(target) if callable(report) else report
            Path(args[args.index("-r") + 1]).write_text(body, encoding="utf-8")
        return CommandOutput(returncode, "", stderr, 0.1, **output)

    monkeypatch.setattr(gl, "run_command", run_command)
    return calls


def test_the_command_has_every_protective_flag_and_runs_outside_the_repo(tmp_path, monkeypatch):
    calls = _fake_run(monkeypatch)
    _write(tmp_path, "a.py", "x\n")
    _write(tmp_path, ".gitleaksignore", "x\n")
    _write(tmp_path, "d/.gitleaksignore", "x\n")
    _write(tmp_path, ".git/config", "x\n")
    result = GitleaksScanner("gl").run(tmp_path, timeout=30)
    call = calls[-1]
    args = call["args"]
    assert args[:2] == ["gl", "dir"]
    assert not Path(args[2]).is_relative_to(tmp_path)
    for flag in ("--ignore-gitleaks-allow", "--redact=100"):
        assert flag in args
    assert args[args.index("--exit-code") + 1] == "0"
    assert args[args.index("-f") + 1] == "json"
    assert call["ignore"] == []
    assert "useDefault = true" in call["config"]
    assert call["files"] == [".gitleaksignore.sn-scanned", "a.py", "d/.gitleaksignore.sn-scanned"]
    assert not Path(call["cwd"]).is_relative_to(tmp_path)
    assert not Path(args[args.index("-r") + 1]).exists()
    assert result.status == STATUS_OK and result.coverage.scanned == [".gitleaksignore", "a.py", "d/.gitleaksignore"]


@pytest.mark.parametrize(
    "output",
    [
        {"returncode": 2, "stderr": "boom"},
        {"report": None},
        {"report": "not json"},
        {"report": '{"a": 1}'},
        {"report": '[{"RuleID": "x"}]'},
    ],
    ids=["exit-code", "no-report", "bad-json", "not-a-list", "row-without-file"],
)
def test_a_failed_run_is_an_error_and_never_a_clean_result(tmp_path, monkeypatch, output):
    _fake_run(monkeypatch, **output)
    _write(tmp_path, "a.py", "x\n")
    result = GitleaksScanner("gl").run(tmp_path, timeout=30)
    assert result.status == STATUS_ERROR and result.error == FAILED_SENTENCE
    assert [g.reason for g in result.coverage.gaps] == [FAILED_SENTENCE]
    assert decide([result]).label is Label.INSUFFICIENT


def test_an_error_never_carries_the_output_of_the_program(tmp_path, monkeypatch):
    key = fake_key()
    _fake_run(monkeypatch, returncode=1, stderr=f"failed near {key}", report=key)
    _write(tmp_path, "a.py", f"{key}\n")
    assert key not in repr(GitleaksScanner("gl").run(tmp_path, timeout=30))


def test_an_error_line_in_the_log_makes_the_scan_incomplete(tmp_path, monkeypatch):
    _fake_run(monkeypatch, stderr="12:00AM ERR could not read a file\n")
    _write(tmp_path, "a.py", "x\n")
    result = GitleaksScanner("gl").run(tmp_path, timeout=30)
    assert result.status == STATUS_OK and result.coverage.complete is False


def test_missing_program_says_what_to_install(tmp_path):
    _write(tmp_path, "a.py", "x\n")
    result = GitleaksScanner(str(tmp_path / "no-such-gitleaks")).run(tmp_path, timeout=30)
    assert result.status == STATUS_ERROR and result.error == NOT_FOUND_SENTENCE
    assert "SILVERNEEDLE_GITLEAKS_BIN" in NOT_FOUND_SENTENCE and ":" not in NOT_FOUND_SENTENCE + FAILED_SENTENCE
    assert decide([result]).label is Label.INSUFFICIENT


def test_web_and_python_say_the_same_sentences():
    web = (ROOT / "apps" / "web" / "src" / "domain" / "reasons.ts").read_text(encoding="utf-8")
    assert NOT_FOUND_SENTENCE in web and FAILED_SENTENCE in web


def test_the_path_comes_from_the_environment(monkeypatch):
    monkeypatch.setenv("SILVERNEEDLE_GITLEAKS_BIN", "somewhere")
    assert GitleaksScanner().binary == "somewhere"


def test_gitleaks_is_one_of_the_scanners_of_a_check():
    assert "gitleaks" in [s.name for s in default_scanners()]


def test_the_agent_does_not_investigate_a_secret():
    finding = Finding("gitleaks", "github-pat", "MEDIUM", KIND_EXPOSED_SECRET, "m", "a.py", 1)
    assert pick_warning([finding]) is None


def test_the_note_says_it_is_the_owners_mistake():
    note = explain_note(Finding("gitleaks", "github-pat", "MEDIUM", KIND_EXPOSED_SECRET, "m", "a.py", 1))
    assert "khoá bí mật" in note and "chủ repo đã để lộ" in note


# --- hiding the value from the agents --------------------------------------------------------


def test_masking_hides_the_lines_and_keeps_the_numbering(tmp_path):
    key = fake_key()
    (tmp_path / "a.py").write_bytes(f"one\r\ntoken = '{key}'\r\nline\x0ctwo\r\n{key}\r\n{key}\r\nend".encode())
    mask_secrets(tmp_path, [
        Finding("gitleaks", "github-pat", "MEDIUM", KIND_EXPOSED_SECRET, "m", "a.py", 2),
        Finding("gitleaks", "private-key", "MEDIUM", KIND_EXPOSED_SECRET, "m", "a.py", 4, end_line=5),
    ])
    lines = (tmp_path / "a.py").read_bytes().split(b"\r\n")
    assert len(lines) == 6 and lines[0] == b"one" and lines[5] == b"end"
    assert key.encode() not in b"".join(lines)
    tools = ReadOnlyTools(tmp_path)
    assert key not in tools.read_file("a.py") + tools.grep("token")


def test_masking_refuses_a_path_outside_the_folder(tmp_path):
    (tmp_path / "out.txt").write_text("keep", encoding="utf-8")
    (tmp_path / "repo").mkdir()
    with pytest.raises(ValueError):
        mask_secrets(tmp_path / "repo", [Finding("gitleaks", "r", "MEDIUM", KIND_EXPOSED_SECRET, "m", "../out.txt", 1)])
    assert (tmp_path / "out.txt").read_text(encoding="utf-8") == "keep"


def _qa(tmp_path, scanner_run, monkeypatch):
    seen = []

    def fetch(url, dest):
        _write(dest, "README.md", f"Set the token.\ntoken = {fake_key()}\n")
        return type("Info", (), {"commit": "a" * 40, "subdir": None, "blocked": ()})()

    def answer(inp, qa_dir, model, cancelled):
        seen.append((inp.source / "README.md").read_text(encoding="utf-8"))
        return {"status": "done", "reason": "ok", "answer": "", "points": [], "unknown": []}

    monkeypatch.setattr("core.qa.run.answer", answer)
    monkeypatch.setattr(GitleaksScanner, "run", scanner_run)
    job = QaJob(qid="b" * 32, question="?", source_url="https://github.com/o/r", commit="a" * 40, label="Cần xem kỹ",
                label_key="REVIEW", reasons=(), created_at="2027-01-01T00:00:00+00:00")
    return run_question(job, tmp_path / "qa", cancelled=lambda: False, fetch=fetch, model=object()), seen


@real
def test_a_question_reads_the_source_with_the_key_hidden(tmp_path, monkeypatch):
    binary = _binary()
    monkeypatch.setenv(gl.BIN_ENV, binary)
    original = GitleaksScanner.run
    result, seen = _qa(tmp_path, original, monkeypatch)
    assert result["status"] == "done"
    assert fake_key() not in seen[0] and "Set the token." in seen[0]


def test_a_question_fails_rather_than_read_unchecked_text_when_the_secret_scan_breaks(tmp_path, monkeypatch):
    def broken(self, target, timeout, cancelled=None):
        return gl._failed([], None, 0.0, FAILED_SENTENCE)

    result, seen = _qa(tmp_path, broken, monkeypatch)
    assert result["status"] == "failed" and seen == []


def test_the_sentence_says_the_key_may_only_be_an_example_and_is_not_cut_off():
    # 34 characters, as long as the longest rule ids of Gitleaks
    finding = Finding("gitleaks", "authress-service-client-access-key", "MEDIUM", KIND_EXPOSED_SECRET, "m", "a.py", 1)
    note = explain_note(finding)
    assert "giống khoá bí mật" in note and "chỉ là ví dụ" in note and "chủ repo đã để lộ" in note
    assert len(note) <= 200
