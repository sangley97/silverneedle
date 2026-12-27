from core.scanners.base import (
    KIND_CREDENTIAL_ACCESS,
    KIND_DATA_EXFILTRATION,
    KIND_DOWNLOAD_AND_RUN,
    KIND_INSTALL_SCRIPT,
    KIND_MALICIOUS_PACKAGE,
    KIND_OTHER,
    KIND_VULNERABLE_DEPENDENCY,
    STATUS_ERROR,
    STATUS_OK,
    STATUS_TIMEOUT,
    Coverage,
    Finding,
    Gap,
    ScanResult,
)
from core.verdict import Label, decide


def _finding(kind=KIND_OTHER, severity="HIGH", file="SKILL.md", line=3, rule="R1"):
    return Finding(scanner="skillspector", rule_id=rule, severity=severity, kind=kind,
                   message="msg", file=file, line=line)


def _result(findings=(), complete=True, status=STATUS_OK, gaps=(), error=None):
    return ScanResult(
        scanner="skillspector",
        status=status,
        version="2.14.0",
        exit_code=0,
        findings=list(findings),
        coverage=Coverage(scanned=["SKILL.md"], gaps=list(gaps), complete=complete),
        error=error,
    )


def test_clean_complete_scan_says_no_issues_seen_in_scanned_part():
    verdict = decide([_result()])
    assert verdict.label is Label.NO_ISSUES_SEEN


def test_partial_scan_without_findings_is_insufficient_not_no_issues():
    verdict = decide([_result(complete=False, gaps=[Gap("SKILL.md", "not fully inspected")])])
    assert verdict.label is Label.INSUFFICIENT
    assert "not fully inspected" in verdict.not_scanned[0]


def test_incomplete_result_without_gap_details_still_lists_something_not_scanned():
    verdict = decide([_result(complete=False)])
    assert verdict.label is Label.INSUFFICIENT
    assert verdict.not_scanned and "chưa đầy đủ" in verdict.not_scanned[0]


def test_scanner_error_without_findings_is_insufficient():
    verdict = decide([_result(status=STATUS_ERROR, complete=False, error="exit 2")])
    assert verdict.label is Label.INSUFFICIENT
    assert verdict.errors == ["skillspector: exit 2"]


def test_timeout_is_insufficient():
    verdict = decide([_result(status=STATUS_TIMEOUT, complete=False)])
    assert verdict.label is Label.INSUFFICIENT


def test_no_scanner_results_is_insufficient():
    assert decide([]).label is Label.INSUFFICIENT


def test_unsupported_language_forces_insufficient_even_when_clean():
    verdict = decide([_result()], unsupported=["Go: language not covered by scanners"])
    assert verdict.label is Label.INSUFFICIENT
    assert any("chưa hỗ trợ" in line for line in verdict.not_scanned)


def test_confirmed_download_and_run_with_file_and_line_is_not_recommended():
    verdict = decide([_result([_finding(kind=KIND_DOWNLOAD_AND_RUN, severity="HIGH")])])
    assert verdict.label is Label.NOT_RECOMMENDED


def test_confirmed_exfiltration_with_file_and_line_is_not_recommended():
    verdict = decide([_result([_finding(kind=KIND_DATA_EXFILTRATION, severity="CRITICAL")])])
    assert verdict.label is Label.NOT_RECOMMENDED


def test_malicious_package_is_not_recommended_regardless_of_location():
    verdict = decide([_result([_finding(kind=KIND_MALICIOUS_PACKAGE, severity="LOW", file=None, line=None)])])
    assert verdict.label is Label.NOT_RECOMMENDED


def test_exfiltration_without_line_is_not_blocking_but_needs_review():
    verdict = decide([_result([_finding(kind=KIND_DATA_EXFILTRATION, severity="HIGH", line=None)])])
    assert verdict.label is Label.REVIEW


def test_high_credential_access_needs_review_not_not_recommended():
    verdict = decide([_result([_finding(kind=KIND_CREDENTIAL_ACCESS, severity="HIGH")])])
    assert verdict.label is Label.REVIEW


def test_medium_finding_needs_review():
    verdict = decide([_result([_finding(severity="MEDIUM")])])
    assert verdict.label is Label.REVIEW


def test_unknown_severity_needs_review():
    verdict = decide([_result([_finding(severity="UNKNOWN")])])
    assert verdict.label is Label.REVIEW


def test_install_script_needs_review_even_at_low_severity():
    verdict = decide([_result([_finding(kind=KIND_INSTALL_SCRIPT, severity="LOW")])])
    assert verdict.label is Label.REVIEW


def test_vulnerable_dependency_high_needs_review():
    verdict = decide([_result([_finding(kind=KIND_VULNERABLE_DEPENDENCY, severity="HIGH")])])
    assert verdict.label is Label.REVIEW


def test_review_wins_over_incomplete_scan():
    verdict = decide([_result([_finding(severity="HIGH")], complete=False)])
    assert verdict.label is Label.REVIEW
    assert verdict.not_scanned  # the gap is still shown next to the label


def test_low_finding_needs_review_and_never_reads_as_no_issues():
    verdict = decide([_result([_finding(severity="LOW")])])
    assert verdict.label is Label.REVIEW
    assert verdict.evidence == ["[LOW] SKILL.md:3: msg"]


def test_low_finding_on_complete_scan_is_still_review():
    verdict = decide([_result([_finding(kind=KIND_OTHER, severity="LOW", file=None, line=None)])])
    assert verdict.label is Label.REVIEW


def test_medium_exfiltration_alone_stays_review():
    verdict = decide([_result([_finding(kind=KIND_DATA_EXFILTRATION, severity="MEDIUM")])])
    assert verdict.label is Label.REVIEW


def test_credential_read_and_exfiltration_on_same_file_and_line_is_not_recommended():
    findings = [
        _finding(kind=KIND_CREDENTIAL_ACCESS, severity="HIGH", file="SKILL.md", line=14),
        _finding(kind=KIND_DATA_EXFILTRATION, severity="MEDIUM", file="SKILL.md", line=14, rule="E1"),
    ]
    assert decide([_result(findings)]).label is Label.NOT_RECOMMENDED


def test_pair_holds_even_when_both_findings_are_low_severity():
    findings = [
        _finding(kind=KIND_CREDENTIAL_ACCESS, severity="LOW", file="a.py", line=2),
        _finding(kind=KIND_DATA_EXFILTRATION, severity="LOW", file="a.py", line=2, rule="E1"),
    ]
    assert decide([_result(findings)]).label is Label.NOT_RECOMMENDED


def test_credential_read_and_exfiltration_on_different_lines_is_only_review():
    findings = [
        _finding(kind=KIND_CREDENTIAL_ACCESS, severity="HIGH", file="SKILL.md", line=14),
        _finding(kind=KIND_DATA_EXFILTRATION, severity="MEDIUM", file="SKILL.md", line=15, rule="E1"),
    ]
    assert decide([_result(findings)]).label is Label.REVIEW


def test_credential_read_and_exfiltration_in_different_files_is_only_review():
    findings = [
        _finding(kind=KIND_CREDENTIAL_ACCESS, severity="HIGH", file="a.sh", line=3),
        _finding(kind=KIND_DATA_EXFILTRATION, severity="MEDIUM", file="b.sh", line=3, rule="E1"),
    ]
    assert decide([_result(findings)]).label is Label.REVIEW


def test_pair_without_location_does_not_block():
    findings = [
        _finding(kind=KIND_CREDENTIAL_ACCESS, severity="HIGH", file=None, line=None),
        _finding(kind=KIND_DATA_EXFILTRATION, severity="MEDIUM", file=None, line=None, rule="E1"),
    ]
    assert decide([_result(findings)]).label is Label.REVIEW


def test_evidence_names_file_and_line():
    verdict = decide([_result([_finding(severity="HIGH", file="scripts/helper.sh", line=3)])])
    assert verdict.evidence == ["[HIGH] scripts/helper.sh:3: msg"]


def test_scanned_list_states_version_and_completeness():
    verdict = decide([_result(complete=False)])
    assert verdict.scanned == ["skillspector 2.14.0: 1 thành phần, chưa đầy đủ"]


def test_label_set_has_no_safe_value():
    values = {label.value.lower() for label in Label}
    assert not any("an toàn" in v or "safe" in v for v in values)
