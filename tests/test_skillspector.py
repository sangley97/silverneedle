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
    assert any("đang tắt nên không chạy: semantic_x" in g.reason for g in result.coverage.gaps)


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


def test_limitation_makes_scan_incomplete_even_when_is_complete_is_true():
    # Rules-8: limitations are inputs to completeness, so the scanner's own flag does not decide it.
    result = _parse(_report(limitations=["something was skipped"]))
    assert result.coverage.complete is False
    assert any("something was skipped" in g.reason for g in result.coverage.gaps)


def test_limitations_with_is_complete_false_make_scan_incomplete():
    report = _report(limitations=["something was skipped"])
    report["analysis_completeness"]["is_complete"] = False
    assert _parse(report).coverage.complete is False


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

    def fake(args, timeout, cwd=None, cancelled=None):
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

    def fake(args, timeout, cwd=None, cancelled=None):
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
    def fake(args, timeout, cwd=None, cancelled=None):
        if args[1:2] == ["--version"]:
            return CommandOutput(0, "SkillSpector v2.14.0", "", 0.1)
        return CommandOutput(code, "", "Error: something", 0.5)

    monkeypatch.setattr(sk, "run_command", fake)
    result = SkillSpectorScanner(binary="skillspector").run(tmp_path, timeout=60)
    assert result.status == STATUS_ERROR
    assert result.coverage.complete is False
    assert result.findings == []


def test_run_invalid_json_is_an_error(monkeypatch, tmp_path):
    def fake(args, timeout, cwd=None, cancelled=None):
        if args[1:2] == ["--version"]:
            return CommandOutput(0, "", "", 0.1)
        return CommandOutput(0, "not json", "", 0.5)

    monkeypatch.setattr(sk, "run_command", fake)
    result = SkillSpectorScanner(binary="skillspector").run(tmp_path, timeout=60)
    assert result.status == STATUS_ERROR
    assert "not a JSON report" in result.error


def test_run_timeout_is_reported(monkeypatch, tmp_path):
    def fake(args, timeout, cwd=None, cancelled=None):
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


def test_missing_binary_says_in_vietnamese_what_to_do(tmp_path):
    result = SkillSpectorScanner(binary="definitely-not-installed-silverneedle").run(tmp_path, timeout=30)
    assert result.status == STATUS_ERROR
    assert result.error == sk.NOT_FOUND_SENTENCE
    assert [g.reason for g in result.coverage.gaps] == [sk.NOT_FOUND_SENTENCE]
    assert "SILVERNEEDLE_SKILLSPECTOR_BIN" in sk.NOT_FOUND_SENTENCE
    assert "SkillSpector 2.14.0" in sk.NOT_FOUND_SENTENCE
    assert "scanner failed" not in sk.NOT_FOUND_SENTENCE


def test_scanner_error_sentences_fit_the_event_and_have_no_colon():
    # The event log cuts a summary at SUMMARY_MAX (200). The fix must not be cut off, and a colon
    # would confuse the reader's line parser (core/workflow/check.py, _short; apps/web reasons.ts).
    from core.events.models import SUMMARY_MAX

    for sentence in (sk.NOT_FOUND_SENTENCE, sk.FAILED_SENTENCE):
        assert ":" not in sentence
        assert len("skillspector: skill: " + sentence) <= SUMMARY_MAX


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


# --- P1: exact kind mapping, confidence, completeness flag -----------------------------

def _issue_with(rule_id, category, pattern, severity="HIGH", confidence=0.9):
    issue = _issue(category, pattern, severity)
    issue["id"] = rule_id
    issue["confidence"] = confidence
    return issue


def test_env_variable_harvesting_is_credential_access_not_exfiltration():
    # last30days case: E2 sits under the "Data Exfiltration" category but only reads env vars.
    issue = _issue_with("E2", "Data Exfiltration", "Env Variable Harvesting")
    finding = parse_report(_report(issues=[issue]), exit_code=1, duration_seconds=0, version=None, command=[]).findings[0]
    assert finding.kind == "credential_access"


def test_external_transmission_is_data_exfiltration():
    issue = _issue_with("E1", "Data Exfiltration", "External Transmission")
    finding = parse_report(_report(issues=[issue]), exit_code=1, duration_seconds=0, version=None, command=[]).findings[0]
    assert finding.kind == "data_exfiltration"


def test_external_transmission_instructions_is_not_data_exfiltration():
    issue = _issue_with("P3", "Prompt Injection", "External Transmission Instructions")
    finding = parse_report(_report(issues=[issue]), exit_code=1, duration_seconds=0, version=None, command=[]).findings[0]
    assert finding.kind == "prompt_injection"


def test_credential_access_by_pattern_name_and_category_fallback():
    issue = _issue_with("PE3", "Privilege Escalation", "Credential Access")
    finding = parse_report(_report(issues=[issue]), exit_code=1, duration_seconds=0, version=None, command=[]).findings[0]
    assert finding.kind == "credential_access"


def test_confidence_is_parsed_and_bad_values_become_none():
    good = _issue_with("E2", "x", "Env Variable Harvesting", confidence=0.8)
    bad = _issue_with("E2", "x", "Env Variable Harvesting", confidence="high")
    missing = _issue("x", "Env Variable Harvesting", "HIGH")
    findings = parse_report(_report(issues=[good, bad, missing]), exit_code=1, duration_seconds=0,
                            version=None, command=[]).findings
    assert [f.confidence for f in findings] == [0.8, None, None]


def test_complete_with_caveats_counts_as_complete_when_is_complete_is_true():
    report = _report()
    report["analysis_completeness"]["status"] = "complete_with_caveats"
    result = parse_report(report, exit_code=0, duration_seconds=0, version=None, command=[])
    assert result.coverage.complete is True


def test_failed_analyzer_makes_scan_incomplete_even_when_is_complete_is_true():
    report = _report(analyzers=[{"analyzer_id": "llm", "status": "failed"}])
    result = parse_report(report, exit_code=0, duration_seconds=0, version=None, command=[])
    assert result.coverage.complete is False


# --- rules-8: completeness recomputed from rows, counts, analyzers, limitations --------

from core.scanners.skillspector import _ranges  # noqa: E402


def _ref(source, line, target, status="uninspected"):
    return {"source_path": source, "line": line, "target_path": target, "status": status}


def _row(reason, path, line=None, **extra):
    row = {"outcome": "partial", "reason_code": reason, "path": path, "start_line": line, "end_line": line}
    row.update(extra)
    return row


def _folder_report(components, *, rows=(), refs=(), analyzers=(), limitations=(), partially=0, entirely=0):
    report = _report(ledger=rows, analyzers=analyzers, limitations=limitations)
    report["components"] = [{"path": p} for p in components]
    completeness = report["analysis_completeness"]
    completeness["references"] = list(refs)
    completeness["partially_inspected_files"] = partially
    completeness["entirely_uninspected_files"] = entirely
    return report


def _check(report, folder=None):
    return parse_report(report, exit_code=0, duration_seconds=0, version=None, command=[], folder=folder)


def _write(root, rel, text="x\n"):
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def test_ranges_join_consecutive_numbers_and_split_the_rest():
    assert _ranges({260, 261, 262, 359}) == "260-262, 359"
    assert _ranges({4}) == "4"
    assert _ranges({1, 2, 3, 5}) == "1-3, 5"


def test_uninspected_reference_is_pulled_once_per_file_with_merged_lines(tmp_path):
    _write(tmp_path, "SKILL.md", "See REFERENCE.md.\nSee REFERENCE.md again.\n")
    _write(tmp_path, "REFERENCE.md", "big\n")
    rows = [_row("referenced_uninspected", "SKILL.md", 1), _row("referenced_uninspected", "SKILL.md", 2)]
    refs = [_ref("SKILL.md", 1, "REFERENCE.md"), _ref("SKILL.md", 2, "REFERENCE.md")]
    report = _folder_report(["SKILL.md", "REFERENCE.md"], rows=rows, refs=refs)
    result = _check(report, tmp_path)
    assert result.coverage.complete is False
    assert [(g.item, g.reason) for g in result.coverage.gaps] == [("SKILL.md", "Chưa đọc hết REFERENCE.md dòng 1-2")]


def test_uninspected_reference_with_lines_260_to_359_reads_like_the_page(tmp_path):
    _write(tmp_path, "SKILL.md", "x\n" * 400)
    _write(tmp_path, "REFERENCE.md", "big\n")
    rows = [_row("referenced_uninspected", "SKILL.md", n) for n in range(260, 360)]
    refs = [_ref("SKILL.md", n, "REFERENCE.md") for n in range(260, 360)]
    result = _check(_folder_report(["SKILL.md"], rows=rows, refs=refs), tmp_path)
    assert result.coverage.gaps[0].reason == "Chưa đọc hết REFERENCE.md dòng 260-359"


def test_regex_text_as_a_missing_target_is_not_pulled(tmp_path):
    _write(tmp_path, "SKILL.md", "Match ^(foo|bar).*\\.md$ in the output.\n")
    rows = [_row("referenced_uninspected", "SKILL.md", 1)]
    refs = [_ref("SKILL.md", 1, "^(foo|bar).*\\.md$")]
    result = _check(_folder_report(["SKILL.md"], rows=rows, refs=refs), tmp_path)
    assert result.coverage.complete is True


def test_missing_command_target_of_a_reference_is_pulled(tmp_path):
    _write(tmp_path, "SKILL.md", "Run `python scripts/setup.py`.\n")
    rows = [_row("referenced_uninspected", "SKILL.md", 1)]
    refs = [_ref("SKILL.md", 1, "scripts/setup.py")]
    result = _check(_folder_report(["SKILL.md"], rows=rows, refs=refs), tmp_path)
    assert result.coverage.complete is False


def test_target_outside_the_folder_is_pulled_even_when_it_exists(tmp_path):
    _write(tmp_path, "outside/x.md", "outside\n")
    _write(tmp_path, "skill/SKILL.md", "See ../outside/x.md\n")
    rows = [_row("referenced_uninspected", "SKILL.md", 1)]
    refs = [_ref("SKILL.md", 1, "../outside/x.md")]
    result = _check(_folder_report(["SKILL.md"], rows=rows, refs=refs), tmp_path / "skill")
    assert result.coverage.complete is False


def test_fully_read_folder_target_is_not_pulled(tmp_path):
    _write(tmp_path, "SKILL.md", "See docs/.\n")
    _write(tmp_path, "docs/a.md", "a\n")
    _write(tmp_path, "docs/b.md", "b\n")
    rows = [_row("referenced_uninspected", "SKILL.md", 1)]
    refs = [_ref("SKILL.md", 1, "docs")]
    report = _folder_report(["SKILL.md", "docs/a.md", "docs/b.md"], rows=rows, refs=refs)
    result = _check(report, tmp_path)
    assert result.coverage.complete is True
    assert result.coverage.gaps == []


def test_folder_target_with_an_uninspected_file_is_pulled(tmp_path):
    _write(tmp_path, "SKILL.md", "See docs/.\n")
    _write(tmp_path, "docs/a.md", "a\n")
    _write(tmp_path, "docs/b.md", "b\n")
    rows = [_row("referenced_uninspected", "SKILL.md", 1)]
    refs = [_ref("SKILL.md", 1, "docs")]
    result = _check(_folder_report(["SKILL.md", "docs/a.md"], rows=rows, refs=refs), tmp_path)
    assert result.coverage.complete is False


def test_folder_target_with_a_link_is_pulled(tmp_path, monkeypatch):
    _write(tmp_path, "SKILL.md", "See docs/.\n")
    _write(tmp_path, "docs/a.md", "a\n")
    monkeypatch.setattr(Path, "is_symlink", lambda self: self.name == "a.md")
    rows = [_row("referenced_uninspected", "SKILL.md", 1)]
    refs = [_ref("SKILL.md", 1, "docs")]
    result = _check(_folder_report(["SKILL.md", "docs/a.md"], rows=rows, refs=refs), tmp_path)
    assert result.coverage.complete is False


def test_degraded_analyzer_is_explained_only_when_counts_and_rows_match(tmp_path):
    _write(tmp_path, "SKILL.md", "See docs/.\n")
    _write(tmp_path, "docs/a.md", "a\n")
    message = "Analyzer semantic_x status: degraded."
    analyzer = {"analyzer_id": "semantic_x", "status": "degraded", "partial": 1, "failed": 0,
                "skipped": 0, "unaccounted": 0, "message": message}
    linked = _row("referenced_uninspected", "SKILL.md", 1, analyzers=["semantic_x"])
    refs = [_ref("SKILL.md", 1, "docs")]
    report = _folder_report(["SKILL.md", "docs/a.md"], rows=[linked], refs=refs, analyzers=[analyzer],
                            limitations=[message], partially=1)
    assert _check(report, tmp_path).coverage.complete is True


def test_degraded_analyzer_without_a_linked_row_is_pulled(tmp_path):
    analyzer = {"analyzer_id": "semantic_x", "status": "degraded", "partial": 1, "failed": 0,
                "skipped": 0, "unaccounted": 0}
    report = _folder_report(["SKILL.md"], analyzers=[analyzer], partially=1)
    assert _check(report, tmp_path).coverage.complete is False


def test_degraded_analyzer_whose_partial_count_does_not_match_is_pulled(tmp_path):
    _write(tmp_path, "SKILL.md", "x\n")
    analyzer = {"analyzer_id": "semantic_x", "status": "degraded", "partial": 2, "failed": 0,
                "skipped": 0, "unaccounted": 0}
    linked = _row("referenced_uninspected", "SKILL.md", 1, analyzers=["semantic_x"])
    report = _folder_report(["SKILL.md"], rows=[linked], analyzers=[analyzer], partially=2)
    assert _check(report, tmp_path).coverage.complete is False


def test_degraded_analyzer_with_a_failed_or_skipped_unit_is_pulled(tmp_path):
    for field in ("failed", "skipped", "unaccounted"):
        analyzer = {"analyzer_id": "semantic_x", "status": "degraded", "partial": 1, "failed": 0,
                    "skipped": 0, "unaccounted": 0}
        analyzer[field] = 1
        linked = _row("referenced_uninspected", "SKILL.md", 1, analyzers=["semantic_x"])
        report = _folder_report(["SKILL.md"], rows=[linked], analyzers=[analyzer], partially=1)
        assert _check(report, tmp_path).coverage.complete is False, field


def test_every_reason_code_pulls_including_xsd_and_md_files(tmp_path):
    for reason in ("static_parse_limit", "obfuscated_instruction_text", "size_limit", "runtime_limit",
                   "some_new_reason"):
        for path in ("schema.xsd", "NOTES.md", "SKILL.md"):
            report = _folder_report([path], rows=[_row(reason, path, 3)])
            assert _check(report, tmp_path).coverage.complete is False, (reason, path)


def test_partial_count_with_no_row_is_pulled(tmp_path):
    report = _folder_report(["SKILL.md"], partially=1)
    assert _check(report, tmp_path).coverage.complete is False


def test_entirely_uninspected_files_pull_the_label(tmp_path):
    assert _check(_folder_report(["SKILL.md"], entirely=1), tmp_path).coverage.complete is False


def test_is_complete_flag_is_recomputed_not_trusted(tmp_path):
    _write(tmp_path, "SKILL.md", "x\n")
    report = _folder_report(["SKILL.md"])
    report["analysis_completeness"]["is_complete"] = False
    assert _check(report, tmp_path).coverage.complete is True
    dirty = _folder_report(["SKILL.md"], limitations=["something was skipped"])
    dirty["analysis_completeness"]["is_complete"] = True
    assert _check(dirty, tmp_path).coverage.complete is False


def test_two_references_on_one_line_are_both_checked(tmp_path):
    # "go test ./... then read other.md": the first target is read, the second is not. The second must still be pulled.
    _write(tmp_path, "SKILL.md", "Run go test ./... then read other.md.\n")
    _write(tmp_path, "first.md", "first\n")
    _write(tmp_path, "other.md", "other\n")
    rows = [_row("referenced_uninspected", "SKILL.md", 1)]
    refs = [_ref("SKILL.md", 1, "first.md"), _ref("SKILL.md", 1, "other.md")]
    result = _check(_folder_report(["SKILL.md", "first.md", "other.md"], rows=rows, refs=refs), tmp_path)
    assert result.coverage.complete is False
    reasons = sorted(g.reason for g in result.coverage.gaps)
    assert reasons == ["Chưa đọc hết first.md dòng 1", "Chưa đọc hết other.md dòng 1"]


def test_resolved_reference_that_was_read_is_not_pulled_even_on_a_line_with_a_command(tmp_path):
    # "Run `go test ./...` and then read docs/guide.md": docs/guide.md exists and SkillSpector read it.
    # Only uninspected references are pulled; the line must not turn into a gap.
    _write(tmp_path, "SKILL.md", "Run `go test ./...` and then read docs/guide.md for details.\n")
    _write(tmp_path, "docs/guide.md", "guide\n")
    # SkillSpector reports no row for this line: the only reference on it was read.
    refs = [_ref("SKILL.md", 1, "docs/guide.md", status="resolved")]
    result = _check(_folder_report(["SKILL.md", "docs/guide.md"], rows=[], refs=refs), tmp_path)
    assert result.coverage.complete is True
    assert result.coverage.gaps == []


def test_two_uninspected_references_on_one_line_are_both_still_pulled(tmp_path):
    _write(tmp_path, "SKILL.md", "Run `go test ./...` and then read docs/a.md and docs/b.md.\n")
    _write(tmp_path, "docs/a.md", "a\n")
    _write(tmp_path, "docs/b.md", "b\n")
    rows = [_row("referenced_uninspected", "SKILL.md", 1)]
    refs = [_ref("SKILL.md", 1, "docs/a.md"), _ref("SKILL.md", 1, "docs/b.md")]
    result = _check(_folder_report(["SKILL.md", "docs/a.md", "docs/b.md"], rows=rows, refs=refs), tmp_path)
    assert result.coverage.complete is False
    assert sorted(g.reason for g in result.coverage.gaps) == ["Chưa đọc hết docs/a.md dòng 1", "Chưa đọc hết docs/b.md dòng 1"]
