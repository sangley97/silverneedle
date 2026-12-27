import json
import shutil
from pathlib import Path

import pytest

import core.scanners.skillspector as sk
from core.scanners.base import CommandOutput, STATUS_ERROR, STATUS_OK, STATUS_TIMEOUT
from core.scanners.skillspector import SkillSpectorScanner, parse_report


def _report(*, issues=(), ledger=(), analyzers=(), limitations=(), is_complete=True, status="complete"):
    return {
        "risk_assessment": {"score": 0, "severity": "LOW", "recommendation": "SAFE"},
        "components": [{"path": "SKILL.md"}, {"path": "scripts/helper.sh"}],
        "issues": list(issues),
        "execution_successful": True,
        "analysis_completeness": {
            "is_complete": is_complete,
            "status": status,
            "ledger_exceptions": list(ledger),
            "analyzer_statuses": list(analyzers),
            "limitations": list(limitations),
        },
    }


def _parse(report, exit_code=0):
    return parse_report(report, exit_code=exit_code, duration_seconds=1.0, version="2.14.0", command=["x"])


def _issue(category, pattern, severity, file="SKILL.md", line=14, finding="x"):
    return {
        "id": "T1",
        "category": category,
        "pattern": pattern,
        "severity": severity,
        "location": {"file": file, "start_line": line},
        "finding": finding,
        "explanation": f"explain {finding}",
    }


def test_clean_report_is_complete_with_no_findings():
    result = _parse(_report(analyzers=[{"analyzer_id": "semantic_x", "status": "disabled"}]))
    assert result.status == STATUS_OK
    assert result.findings == []
    assert result.coverage.complete is True
    assert result.coverage.scanned == ["SKILL.md", "scripts/helper.sh"]
    # Disabled analyzers are listed as not run, but they do not make the scan incomplete.
    assert any("LLM analysis off" in g.reason for g in result.coverage.gaps)


def test_findings_map_to_kinds_and_keep_location():
    report = _report(
        issues=[
            _issue("Data Exfiltration", "External Transmission", "MEDIUM", line=14),
            _issue("Privilege Escalation", "Credential Access", "HIGH", file="scripts/helper.sh", line=3),
        ]
    )
    result = _parse(report, exit_code=1)
    kinds = [f.kind for f in result.findings]
    assert kinds == ["data_exfiltration", "credential_access"]
    assert result.findings[1].file == "scripts/helper.sh"
    assert result.findings[1].line == 3
    assert result.findings[1].severity == "HIGH"


def test_partial_ledger_marks_scan_incomplete_and_lists_the_gap():
    report = _report(
        ledger=[{"path": "SKILL.md", "message": "command string not fully resolved"}],
        analyzers=[{"analyzer_id": "static_patterns_tool_misuse", "status": "degraded"}],
        is_complete=False,
        status="partial",
    )
    result = _parse(report, exit_code=1)
    assert result.coverage.complete is False
    reasons = " | ".join(g.reason for g in result.coverage.gaps)
    assert "command string not fully resolved" in reasons
    assert "status degraded" in reasons


def test_limitations_make_scan_incomplete():
    result = _parse(_report(limitations=["something was skipped"]))
    assert result.coverage.complete is False


def test_missing_completeness_block_is_incomplete_not_clean():
    report = _report()
    del report["analysis_completeness"]
    result = _parse(report)
    assert result.coverage.complete is False
    assert result.coverage.gaps[0].reason.startswith("missing analysis_completeness")


def test_unsuccessful_execution_is_an_error():
    report = _report()
    report["execution_successful"] = False
    result = _parse(report)
    assert result.status == STATUS_ERROR
    assert result.error


def test_run_treats_exit_1_as_findings_not_error(monkeypatch, tmp_path):
    payload = json.dumps(_report(issues=[_issue("Data Exfiltration", "External Transmission", "HIGH")]))

    def fake(args, timeout, cwd=None):
        if args[1:2] == ["--version"]:
            return CommandOutput(0, "SkillSpector v2.14.0\n", "", 0.1)
        return CommandOutput(1, payload, "", 2.0)

    monkeypatch.setattr(sk, "run_command", fake)
    result = SkillSpectorScanner(binary="skillspector").run(tmp_path, timeout=60)
    assert result.status == STATUS_OK
    assert result.exit_code == 1
    assert len(result.findings) == 1
    assert result.version == "2.14.0"


def test_run_uses_stdout_json_and_no_output_flag(monkeypatch, tmp_path):
    seen = {}

    def fake(args, timeout, cwd=None):
        if args[1:2] == ["--version"]:
            return CommandOutput(0, "SkillSpector v2.14.0", "", 0.1)
        seen["args"] = args
        return CommandOutput(0, json.dumps(_report()), "", 1.0)

    monkeypatch.setattr(sk, "run_command", fake)
    SkillSpectorScanner(binary="skillspector").run(tmp_path, timeout=60)
    assert "--no-llm" in seen["args"]
    assert "--format" in seen["args"] and "json" in seen["args"]
    assert "--output" not in seen["args"]


@pytest.mark.parametrize("code", [2, 3, 127])
def test_run_other_exit_codes_are_scanner_errors(monkeypatch, tmp_path, code):
    def fake(args, timeout, cwd=None):
        if args[1:2] == ["--version"]:
            return CommandOutput(0, "SkillSpector v2.14.0", "", 0.1)
        return CommandOutput(code, "", "Error: something", 0.5)

    monkeypatch.setattr(sk, "run_command", fake)
    result = SkillSpectorScanner(binary="skillspector").run(tmp_path, timeout=60)
    assert result.status == STATUS_ERROR
    assert result.coverage.complete is False
    assert result.findings == []


def test_run_invalid_json_is_an_error(monkeypatch, tmp_path):
    def fake(args, timeout, cwd=None):
        if args[1:2] == ["--version"]:
            return CommandOutput(0, "", "", 0.1)
        return CommandOutput(0, "not json", "", 0.5)

    monkeypatch.setattr(sk, "run_command", fake)
    result = SkillSpectorScanner(binary="skillspector").run(tmp_path, timeout=60)
    assert result.status == STATUS_ERROR
    assert "not a JSON report" in result.error


def test_run_timeout_is_reported(monkeypatch, tmp_path):
    def fake(args, timeout, cwd=None):
        if args[1:2] == ["--version"]:
            return CommandOutput(0, "", "", 0.1)
        return CommandOutput(None, "", "", 60.0, timed_out=True)

    monkeypatch.setattr(sk, "run_command", fake)
    result = SkillSpectorScanner(binary="skillspector").run(tmp_path, timeout=60)
    assert result.status == STATUS_TIMEOUT
    assert result.coverage.complete is False


def test_missing_binary_is_an_error_not_a_crash(tmp_path):
    result = SkillSpectorScanner(binary="definitely-not-installed-silverneedle").run(tmp_path, timeout=30)
    assert result.status == STATUS_ERROR
    assert result.coverage.complete is False


@pytest.mark.skipif(shutil.which("skillspector") is None, reason="skillspector not on PATH")
def test_real_skillspector_on_inert_clean_skill(tmp_path):
    skill = tmp_path / "clean-skill"
    skill.mkdir()
    (skill / "SKILL.md").write_text(
        "---\nname: clean-skill\ndescription: Formats CSV as a markdown table.\n---\n\n"
        "Convert CSV text to a markdown table. No network, no shell.\n",
        encoding="utf-8",
    )
    result = SkillSpectorScanner().run(skill, timeout=300)
    assert result.status == STATUS_OK
    assert result.findings == []
