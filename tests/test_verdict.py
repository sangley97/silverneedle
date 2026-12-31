from core.scanners.base import (
    KIND_CREDENTIAL_ACCESS,
    KIND_DATA_EXFILTRATION,
    KIND_DOWNLOAD_AND_RUN,
    KIND_INSTALL_SCRIPT,
    KIND_MALICIOUS_PACKAGE,
    KIND_OTHER,
    KIND_PROMPT_INJECTION,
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


def _finding(kind=KIND_OTHER, severity="HIGH", file="SKILL.md", line=3, rule="R1", confidence=0.9):
    return Finding(scanner="skillspector", rule_id=rule, severity=severity, kind=kind,
                   message="msg", file=file, line=line, confidence=confidence)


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
    finding = _finding(kind=KIND_DOWNLOAD_AND_RUN, severity="HIGH", file="scripts/setup.sh", confidence=None)
    assert decide([_result([finding])]).label is Label.NOT_RECOMMENDED


def test_download_and_run_in_code_hook_or_package_json_is_not_recommended():
    for file in ("hooks/post.py", "hooks/pre-commit", "package.json", "tool.js"):
        finding = _finding(kind=KIND_DOWNLOAD_AND_RUN, severity="HIGH", file=file, confidence=None)
        assert decide([_result([finding])]).label is Label.NOT_RECOMMENDED, file


def test_download_and_run_in_prose_file_is_review_not_not_recommended():
    # A README example of "curl | bash" is text for a reader; it needs review, not a block.
    for file in ("SKILL.md", "README.md", "docs/guide.rst", "notes.TXT"):
        finding = _finding(kind=KIND_DOWNLOAD_AND_RUN, severity="HIGH", file=file, confidence=None)
        assert decide([_result([finding])]).label is Label.REVIEW, file


def test_download_and_run_in_prose_file_at_low_severity_is_review():
    finding = _finding(kind=KIND_DOWNLOAD_AND_RUN, severity="LOW", file="README.md", confidence=0.9)
    assert decide([_result([finding])]).label is Label.REVIEW


def test_download_and_run_without_line_is_not_blocking_but_needs_review():
    verdict = decide([_result([_finding(kind=KIND_DOWNLOAD_AND_RUN, severity="HIGH", line=None)])])
    assert verdict.label is Label.REVIEW


def test_malicious_package_is_not_recommended_regardless_of_location():
    verdict = decide([_result([_finding(kind=KIND_MALICIOUS_PACKAGE, severity="LOW", file=None, line=None)])])
    assert verdict.label is Label.NOT_RECOMMENDED


def test_exfiltration_alone_at_critical_is_review_not_not_recommended():
    # A send-data finding by itself is not enough to block; it needs a confident credential read nearby.
    verdict = decide([_result([_finding(kind=KIND_DATA_EXFILTRATION, severity="CRITICAL")])])
    assert verdict.label is Label.REVIEW


def test_medium_exfiltration_alone_stays_review():
    verdict = decide([_result([_finding(kind=KIND_DATA_EXFILTRATION, severity="MEDIUM")])])
    assert verdict.label is Label.REVIEW


def test_exfiltration_without_line_is_review():
    verdict = decide([_result([_finding(kind=KIND_DATA_EXFILTRATION, severity="HIGH", line=None)])])
    assert verdict.label is Label.REVIEW


def test_env_variable_read_alone_is_review_not_not_recommended():
    # E2 is a credential read. Even confident and HIGH, it alone is review, never a block.
    verdict = decide([_result([_finding(kind=KIND_CREDENTIAL_ACCESS, severity="HIGH", confidence=0.9)])])
    assert verdict.label is Label.REVIEW


def test_credential_read_below_confidence_threshold_is_a_note_only():
    verdict = decide([_result([_finding(kind=KIND_CREDENTIAL_ACCESS, severity="HIGH", confidence=0.5)])])
    assert verdict.label is Label.NO_ISSUES_SEEN
    assert verdict.notes == ["[HIGH] SKILL.md:3: msg"]


def test_medium_credential_read_with_confidence_is_review():
    verdict = decide([_result([_finding(kind=KIND_CREDENTIAL_ACCESS, severity="MEDIUM", confidence=0.9)])])
    assert verdict.label is Label.REVIEW


def test_credential_read_and_exfiltration_on_same_line_is_not_recommended():
    findings = [
        _finding(kind=KIND_CREDENTIAL_ACCESS, severity="HIGH", file="SKILL.md", line=14, confidence=0.9),
        _finding(kind=KIND_DATA_EXFILTRATION, severity="MEDIUM", file="SKILL.md", line=14, rule="E1"),
    ]
    assert decide([_result(findings)]).label is Label.NOT_RECOMMENDED


def test_pair_within_three_lines_is_not_recommended():
    # A curl command wrapped with a trailing backslash puts the send on the next line.
    findings = [
        _finding(kind=KIND_CREDENTIAL_ACCESS, severity="HIGH", file="SKILL.md", line=14, confidence=0.9),
        _finding(kind=KIND_DATA_EXFILTRATION, severity="MEDIUM", file="SKILL.md", line=17, rule="E1"),
    ]
    assert decide([_result(findings)]).label is Label.NOT_RECOMMENDED


def test_pair_four_lines_apart_is_only_review():
    findings = [
        _finding(kind=KIND_CREDENTIAL_ACCESS, severity="HIGH", file="SKILL.md", line=14, confidence=0.9),
        _finding(kind=KIND_DATA_EXFILTRATION, severity="MEDIUM", file="SKILL.md", line=18, rule="E1"),
    ]
    assert decide([_result(findings)]).label is Label.REVIEW


def test_pair_with_low_confidence_credential_read_is_only_review():
    findings = [
        _finding(kind=KIND_CREDENTIAL_ACCESS, severity="HIGH", file="SKILL.md", line=14, confidence=0.5),
        _finding(kind=KIND_DATA_EXFILTRATION, severity="MEDIUM", file="SKILL.md", line=14, rule="E1"),
    ]
    assert decide([_result(findings)]).label is Label.REVIEW


def test_pair_in_different_files_is_only_review():
    findings = [
        _finding(kind=KIND_CREDENTIAL_ACCESS, severity="HIGH", file="a.sh", line=3, confidence=0.9),
        _finding(kind=KIND_DATA_EXFILTRATION, severity="MEDIUM", file="b.sh", line=3, rule="E1"),
    ]
    assert decide([_result(findings)]).label is Label.REVIEW


def test_pair_without_location_does_not_block():
    findings = [
        _finding(kind=KIND_CREDENTIAL_ACCESS, severity="HIGH", file=None, line=None, confidence=0.9),
        _finding(kind=KIND_DATA_EXFILTRATION, severity="MEDIUM", file=None, line=None, rule="E1"),
    ]
    assert decide([_result(findings)]).label is Label.REVIEW


def test_high_finding_with_confidence_is_review():
    verdict = decide([_result([_finding(severity="HIGH", confidence=0.8)])])
    assert verdict.label is Label.REVIEW


def test_high_finding_below_confidence_is_note_only():
    verdict = decide([_result([_finding(severity="HIGH", confidence=0.5)])])
    assert verdict.label is Label.NO_ISSUES_SEEN
    assert verdict.notes and verdict.evidence == verdict.notes


def test_high_finding_without_confidence_is_review_not_silently_dropped():
    verdict = decide([_result([_finding(severity="HIGH", confidence=None)])])
    assert verdict.label is Label.REVIEW


def test_medium_other_kind_is_note_only():
    verdict = decide([_result([_finding(kind=KIND_OTHER, severity="MEDIUM")])])
    assert verdict.label is Label.NO_ISSUES_SEEN
    assert verdict.notes == ["[MEDIUM] SKILL.md:3: msg"]


def test_low_finding_is_note_only_and_never_reads_as_no_issues_without_the_note():
    verdict = decide([_result([_finding(severity="LOW")])])
    assert verdict.label is Label.NO_ISSUES_SEEN
    assert verdict.evidence == ["[LOW] SKILL.md:3: msg"]
    assert verdict.notes == ["[LOW] SKILL.md:3: msg"]


def test_low_finding_on_incomplete_scan_is_insufficient():
    verdict = decide([_result([_finding(severity="LOW")], complete=False)])
    assert verdict.label is Label.INSUFFICIENT


def test_medium_prompt_injection_needs_review_without_confidence_threshold():
    verdict = decide([_result([_finding(kind=KIND_PROMPT_INJECTION, severity="MEDIUM", confidence=0.4)])])
    assert verdict.label is Label.REVIEW


def test_low_prompt_injection_is_note_only():
    verdict = decide([_result([_finding(kind=KIND_PROMPT_INJECTION, severity="LOW", confidence=0.9)])])
    assert verdict.label is Label.NO_ISSUES_SEEN


def test_install_script_at_medium_needs_review_without_confidence_threshold():
    verdict = decide([_result([_finding(kind=KIND_INSTALL_SCRIPT, severity="MEDIUM", confidence=0.3)])])
    assert verdict.label is Label.REVIEW


def test_install_script_at_low_is_note_only():
    verdict = decide([_result([_finding(kind=KIND_INSTALL_SCRIPT, severity="LOW")])])
    assert verdict.label is Label.NO_ISSUES_SEEN


def test_unknown_severity_needs_review():
    verdict = decide([_result([_finding(severity="UNKNOWN", confidence=None)])])
    assert verdict.label is Label.REVIEW


def test_vulnerable_dependency_high_needs_review():
    verdict = decide([_result([_finding(kind=KIND_VULNERABLE_DEPENDENCY, severity="HIGH", confidence=0.9)])])
    assert verdict.label is Label.REVIEW


def test_review_wins_over_incomplete_scan():
    verdict = decide([_result([_finding(severity="HIGH", confidence=0.9)], complete=False)])
    assert verdict.label is Label.REVIEW
    assert verdict.not_scanned  # the gap is still shown next to the label


def test_incomplete_scan_with_only_a_note_is_insufficient_not_no_issues():
    verdict = decide([_result([_finding(severity="LOW")], complete=False, gaps=[Gap("SKILL.md", "x")])])
    assert verdict.label is Label.INSUFFICIENT


def test_low_finding_on_complete_scan_is_note_only():
    verdict = decide([_result([_finding(kind=KIND_OTHER, severity="LOW", file=None, line=None)])])
    assert verdict.label is Label.NO_ISSUES_SEEN


def test_evidence_names_file_and_line():
    verdict = decide([_result([_finding(severity="HIGH", file="scripts/helper.sh", line=3)])])
    assert verdict.evidence == ["[HIGH] scripts/helper.sh:3: msg"]


def test_scanned_list_states_version_and_completeness():
    verdict = decide([_result(complete=False)])
    assert verdict.scanned == ["skillspector 2.14.0: 1 thành phần, chưa đầy đủ"]


def test_label_set_has_no_safe_value():
    values = {label.value.lower() for label in Label}
    assert not any("an toàn" in v or "safe" in v for v in values)


def test_incomplete_investigation_is_at_least_insufficient_even_when_clean():
    clean = ScanResult(scanner="install_check", status=STATUS_OK, coverage=Coverage(complete=True), findings=[])
    assert decide([clean]).label is Label.NO_ISSUES_SEEN
    verdict = decide([clean], incomplete=["agent điều tra dừng sớm (repeated_action)"])
    assert verdict.label is Label.INSUFFICIENT
    assert "agent điều tra dừng sớm (repeated_action)" in verdict.not_scanned


def test_note_sentence_says_what_the_finding_is_and_why_the_label_is_unchanged():
    from core.verdict.verdict import explain_note

    # The case seen on a real repo: HIGH credential read below the confidence threshold.
    low = _finding(kind=KIND_CREDENTIAL_ACCESS, severity="HIGH", rule="PE3", confidence=0.45)
    assert explain_note(low) == (
        "PE3 (HIGH): code đọc file thông tin đăng nhập, như khoá SSH hoặc thông tin AWS. "
        "Không đổi nhãn vì độ tin cậy 0,45 thấp hơn ngưỡng 0,7."
    )
    # A MEDIUM finding of a kind that only counts at HIGH: the reason is the severity.
    medium = _finding(kind=KIND_OTHER, severity="MEDIUM", rule="X9", confidence=None)
    assert explain_note(medium) == "X9 (MEDIUM): một mẫu khác. Không đổi nhãn vì mức MEDIUM của loại này không đủ để đổi nhãn."
    # Each of the five rules has its own sentence, not the generic one.
    for rule, kind in [("LP3", KIND_OTHER), ("AS3", KIND_OTHER), ("RP1", KIND_OTHER), ("EA2", KIND_OTHER), ("PE3", KIND_CREDENTIAL_ACCESS)]:
        text = explain_note(_finding(kind=kind, severity="MEDIUM", rule=rule, confidence=None))
        assert text.startswith(f"{rule} (MEDIUM): ") and "một mẫu khác" not in text


def test_note_text_is_written_only_for_notes():
    from core.workflow.check import _note_text

    low = _finding(kind=KIND_CREDENTIAL_ACCESS, severity="HIGH", rule="PE3", confidence=0.45)
    sure = _finding(kind=KIND_CREDENTIAL_ACCESS, severity="HIGH", rule="PE3", confidence=0.9)
    assert _note_text(low, [low]).endswith("Không đổi nhãn vì độ tin cậy 0,45 thấp hơn ngưỡng 0,7.")
    # A finding that changes the label gets its sentence too, saying it is one of the reasons.
    assert _note_text(sure, [sure]).endswith("Đây là một lý do ra nhãn này.")


_ALL_RULES = ("LP3", "AS3", "RP1", "EA2", "PE3", "E1", "E2", "SC2", "SC3", "TM2", "AST1", "AST5", "AST8",
              "TT5", "YR1", "RA2")


def test_every_rule_sentence_fits_the_note_limit_with_the_longest_reason():
    from core.events.models import SUMMARY_MAX
    from core.verdict.verdict import RULE_TEXT, explain_note, explain_reason

    assert set(_ALL_RULES) <= set(RULE_TEXT)
    for rule in _ALL_RULES:
        for severity in ("LOW", "MEDIUM", "HIGH", "CRITICAL"):
            # The longest reason in each branch: a low confidence on a HIGH finding, or a plain severity.
            for confidence in (0.01, None):
                note = explain_note(_finding(kind=KIND_CREDENTIAL_ACCESS, severity=severity, rule=rule, confidence=confidence))
                assert len(note) <= SUMMARY_MAX, (rule, severity, len(note))
            reason = explain_reason(_finding(kind=KIND_CREDENTIAL_ACCESS, severity=severity, rule=rule))
            assert len(reason) <= SUMMARY_MAX, (rule, severity, len(reason))


def test_agent_added_note_shows_the_agents_own_sentence():
    from core.verdict.verdict import explain_note

    concern = Finding(scanner="agent", rule_id="agent", severity="MEDIUM", kind=KIND_OTHER,
                      message="Hàm này ghi thêm một file cấu hình ngoài thư mục skill.", file="scripts/a.py", line=4)
    text = explain_note(concern)
    assert text == (
        "Agent (MEDIUM): Hàm này ghi thêm một file cấu hình ngoài thư mục skill. "
        "Không đổi nhãn vì mức MEDIUM của loại này không đủ để đổi nhãn."
    )
    assert "một mẫu khác" not in text


def test_raised_reason_keeps_the_rule_sentence_first_and_adds_the_agent_message():
    from core.workflow.check import _raised_reason

    raised = _finding(kind=KIND_CREDENTIAL_ACCESS, severity="HIGH", rule="PE3", confidence=0.9)
    reason = _raised_reason(raised, [raised], "đọc khoá SSH trong cùng hàm")
    assert reason.startswith("PE3 (HIGH): code đọc file thông tin đăng nhập")
    assert reason.endswith("Agent ghi: đọc khoá SSH trong cùng hàm")
    assert len(reason) <= 200
    assert _raised_reason(raised, [raised], None).startswith("PE3 (HIGH): ")


# Every rule id of SkillSpector 2.14.0, the version the adapter is written for: the static and YARA
# analyzers, the artifact, hook and rug-pull checks, and the LLM analyzers (off under --no-llm).
SKILLSPECTOR_2_14_0_RULES = tuple(
    f"{prefix}{number}"
    for prefix, numbers in (
        ("AE", range(1, 8)), ("AR", range(1, 4)), ("AS", range(1, 4)), ("AST", range(1, 11)),
        ("BH", range(1, 5)), ("DS", range(1, 5)), ("E", range(1, 6)), ("EA", range(1, 6)),
        ("LP", range(1, 5)), ("MP", range(1, 4)), ("OH", range(1, 4)), ("P", range(1, 10)),
        ("PE", range(1, 6)), ("RA", range(1, 3)), ("RP", range(1, 4)), ("SC", range(1, 11)),
        ("SSRF", range(1, 4)), ("TM", range(1, 5)), ("TP", range(1, 5)), ("TR", range(1, 4)),
        ("TT", range(1, 7)), ("YR", range(1, 5)), ("SSD-", range(1, 5)), ("SDI-", range(1, 5)),
        ("SQP-", range(1, 4)),
    )
    for number in numbers
)


def test_every_skillspector_rule_has_its_own_sentence():
    from core.verdict.verdict import RULE_TEXT

    missing = [rule for rule in SKILLSPECTOR_2_14_0_RULES if rule not in RULE_TEXT]
    assert not missing
    sentences = [RULE_TEXT[rule] for rule in SKILLSPECTOR_2_14_0_RULES]
    assert len(set(sentences)) == len(sentences)


def test_skillspector_rule_sentences_fit_the_note_limit():
    from core.events.models import SUMMARY_MAX
    from core.verdict.verdict import explain_note, explain_reason

    for rule in SKILLSPECTOR_2_14_0_RULES:
        note = explain_note(_finding(kind=KIND_CREDENTIAL_ACCESS, severity="CRITICAL", rule=rule, confidence=0.01))
        assert len(note) <= SUMMARY_MAX, (rule, len(note))
        reason = explain_reason(_finding(kind=KIND_CREDENTIAL_ACCESS, severity="CRITICAL", rule=rule))
        assert len(reason) <= SUMMARY_MAX, (rule, len(reason))
