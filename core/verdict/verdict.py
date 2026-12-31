"""Turn scanner results into one label. Code decides the label; no language model is involved.

Rules are checked in order and the first match wins:
  1. Not recommended: a known-malicious package; a HIGH/CRITICAL download-and-run finding
     that names a file and a line in a code file (not a prose file, see PROSE_SUFFIXES); or a
     data-exfiltration finding (MEDIUM or worse) within
     PAIR_WINDOW lines of a HIGH/CRITICAL credential-access finding in the same file, where
     the credential finding has confidence >= CONFIDENCE_MIN. A single exfiltration or
     credential finding never gives this label by itself.
  2. Review: any of
       - UNKNOWN severity;
       - HIGH/CRITICAL with confidence >= CONFIDENCE_MIN;
       - prompt injection at MEDIUM or worse (no confidence threshold);
       - data exfiltration, download-and-run or install script at MEDIUM or worse
         (no confidence threshold); download-and-run in a prose file at any severity;
       - credential access at any severity with confidence >= CONFIDENCE_MIN.
  3. Insufficient information: a scanner failed or timed out, a scan is incomplete,
     no scanner ran, or the input language is not supported. This applies even when
     no finding was reported, so a partial scan never reads as "no issues seen".
  4. No issues seen in the part that was scanned (complete scans only).

Findings that do not change the label (other MEDIUM kinds, LOW, and HIGH below the
confidence threshold) are still shown: they are listed in Verdict.notes.

The label set has no "safe" value on purpose.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum

from core.scanners.base import (
    KIND_CREDENTIAL_ACCESS,
    KIND_DATA_EXFILTRATION,
    KIND_DOWNLOAD_AND_RUN,
    KIND_EXPOSED_SECRET,
    KIND_INSTALL_SCRIPT,
    KIND_MALICIOUS_PACKAGE,
    KIND_OTHER,
    KIND_PROMPT_INJECTION,
    KIND_SCANNER_IGNORE,
    KIND_VULNERABLE_DEPENDENCY,
    STATUS_OK,
    Finding,
    ScanResult,
)


class Label(str, Enum):
    NOT_RECOMMENDED = "Không nên cài"
    REVIEW = "Cần xem kỹ"
    INSUFFICIENT = "Chưa đủ thông tin"
    NO_ISSUES_SEEN = "Chưa thấy vấn đề trong phần đã quét"


CONFIDENCE_MIN = 0.7
AGENT_SCANNER = "agent"  # the scanner name of a concern the investigating agent added
PAIR_WINDOW = 3  # lines; a curl command often wraps onto the next line with a backslash
# A download-and-run line in one of these files is text for a reader (a README example),
# not code that a machine runs, so it needs review rather than a block.
PROSE_SUFFIXES = (".md", ".rst", ".txt")
_SEVERITY_RANK = {"LOW": 1, "MEDIUM": 2, "HIGH": 3, "CRITICAL": 4}
_KINDS_REVIEW_AT_MEDIUM = {KIND_DATA_EXFILTRATION, KIND_DOWNLOAD_AND_RUN, KIND_INSTALL_SCRIPT}


@dataclass
class Verdict:
    label: Label
    evidence: list[str] = field(default_factory=list)
    scanned: list[str] = field(default_factory=list)
    not_scanned: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


def decide(
    results: list[ScanResult],
    unsupported: list[str] | None = None,
    incomplete: list[str] | None = None,
) -> Verdict:
    """Return the label and the coverage lists for a set of scanner results.

    unsupported lists reasons the input could not be fully handled (for example a language
    the scanners do not cover). Any entry forces at least INSUFFICIENT.

    incomplete lists reasons the investigation started and did not complete, or should have run
    and could not. Same rule: at least INSUFFICIENT, never a clean label. A heavier label that
    the findings already give (NOT_RECOMMENDED, REVIEW) is kept.
    """
    unsupported = unsupported or []
    incomplete = incomplete or []
    findings = [f for r in results for f in r.findings]
    scanned = [_scanned_line(r) for r in results]
    not_scanned = [f"{r.scanner}: {g.item}: {g.reason}" for r in results for g in r.coverage.gaps]
    # An incomplete result must always name something in the not-scanned list,
    # even when the scanner gave no details.
    not_scanned += [
        f"{r.scanner}: phạm vi quét chưa đầy đủ, máy quét không nêu chi tiết"
        for r in results
        if not r.coverage.gaps and (not r.coverage.complete or r.status != STATUS_OK)
    ]
    not_scanned += [f"chưa hỗ trợ: {reason}" for reason in unsupported]
    not_scanned += incomplete
    errors = [f"{r.scanner}: {r.error}" for r in results if r.error]
    evidence = [_evidence_line(f) for f in findings]

    label = _label(results, findings, unsupported + incomplete)
    notes = [_evidence_line(f) for f in findings if not _counts_for_label(f, findings)]
    return Verdict(
        label=label,
        evidence=evidence,
        scanned=scanned,
        not_scanned=not_scanned,
        errors=errors,
        notes=notes,
    )


def tier_of(finding: Finding, findings: list[Finding]) -> str:
    """How a finding counts in the label: block, review, or note. Used for the event log."""
    if _is_blocking(finding, findings):
        return "block"
    if _needs_review(finding):
        return "review"
    return "note"


def _label(results: list[ScanResult], findings: list[Finding], unsupported: list[str]) -> Label:
    if any(_is_blocking(f, findings) for f in findings):
        return Label.NOT_RECOMMENDED
    if any(_needs_review(f) for f in findings):
        return Label.REVIEW
    if not results or unsupported:
        return Label.INSUFFICIENT
    if any(r.status != STATUS_OK or not r.coverage.complete for r in results):
        return Label.INSUFFICIENT
    return Label.NO_ISSUES_SEEN


def _rank(finding: Finding) -> int:
    return _SEVERITY_RANK.get(finding.severity, 0)


def _confident(finding: Finding) -> bool:
    """A missing confidence counts as meeting the threshold: the scanner did not say it was unsure."""
    return finding.confidence is None or finding.confidence >= CONFIDENCE_MIN


def _is_blocking(finding: Finding, findings: list[Finding]) -> bool:
    if finding.kind == KIND_MALICIOUS_PACKAGE:
        return True
    if finding.kind == KIND_DOWNLOAD_AND_RUN:
        return (
            _rank(finding) >= _SEVERITY_RANK["HIGH"]
            and finding.file is not None
            and finding.line is not None
            and not _is_prose(finding.file)
        )
    if finding.kind == KIND_DATA_EXFILTRATION:
        return _rank(finding) >= _SEVERITY_RANK["MEDIUM"] and _credential_read_nearby(finding, findings)
    return False


def _credential_read_nearby(exfil: Finding, findings: list[Finding]) -> bool:
    """A HIGH+ credential read, confident, in the same file within PAIR_WINDOW lines."""
    if exfil.file is None or exfil.line is None:
        return False
    return any(
        f.kind == KIND_CREDENTIAL_ACCESS
        and _rank(f) >= _SEVERITY_RANK["HIGH"]
        and _confident(f)
        and f.file == exfil.file
        and f.line is not None
        and abs(f.line - exfil.line) <= PAIR_WINDOW
        for f in findings
    )


def _is_prose(file: str) -> bool:
    return file.lower().endswith(PROSE_SUFFIXES)


def _needs_review(finding: Finding) -> bool:
    if finding.severity == "UNKNOWN":
        return True
    if finding.kind == KIND_DOWNLOAD_AND_RUN and finding.file is not None and _is_prose(finding.file):
        return True
    if finding.kind == KIND_PROMPT_INJECTION:
        return _rank(finding) >= _SEVERITY_RANK["MEDIUM"]
    if finding.kind in _KINDS_REVIEW_AT_MEDIUM:
        return _rank(finding) >= _SEVERITY_RANK["MEDIUM"]
    if finding.kind == KIND_CREDENTIAL_ACCESS:
        return _confident(finding)
    if _rank(finding) >= _SEVERITY_RANK["HIGH"]:
        return _confident(finding)
    return False


def _counts_for_label(finding: Finding, findings: list[Finding]) -> bool:
    """True when the finding is one that set the label (blocking or review)."""
    return _is_blocking(finding, findings) or _needs_review(finding)


KIND_TEXT = {
    KIND_MALICIOUS_PACKAGE: "gói đã được báo là độc hại",
    KIND_DOWNLOAD_AND_RUN: "tải code về rồi chạy",
    KIND_DATA_EXFILTRATION: "có thể gửi dữ liệu ra ngoài",
    KIND_CREDENTIAL_ACCESS: "có thể đọc khoá hoặc file thông tin đăng nhập",
    KIND_INSTALL_SCRIPT: "có thể tự chạy code khi cài",
    KIND_VULNERABLE_DEPENDENCY: "thư viện có lỗ hổng đã biết",
    KIND_PROMPT_INJECTION: "có chỗ cố ghi đè chỉ dẫn của agent",
    # PR B and C make these files have no effect; the sentence can then say SilverNeedle does not follow them.
    KIND_SCANNER_IGNORE: "Repo có file có thể khiến máy quét bỏ qua một số chỗ",
    KIND_EXPOSED_SECRET: "có khoá bí mật ghi trong file; đây là lỗi lộ khoá của chủ repo, không phải dấu hiệu hại người cài",
    KIND_OTHER: "một mẫu khác",
}


# Rule-specific meaning for the SkillSpector rules that most often reach a reader as notes. Written
# from SkillSpector's own rule descriptions (pattern names in its PATTERN defaults). A rule without an
# entry falls back to the sentence for its kind.
RULE_TEXT = {
    "LP3": "skill không khai báo quyền công cụ, nên khó biết nó định làm gì",
    "AS3": "skill liệt kê hoặc đọc các skill khác đã cài trên máy, kể cả file SKILL.md của chúng",
    "RP1": "máy chủ MCP hoặc gói được gọi mà không ghim phiên bản, nên nội dung có thể đổi",
    "EA2": "skill có thể tự quyết định việc tác động lớn, như xoá dữ liệu, mà không hỏi người dùng",
    "PE3": "code đọc file thông tin đăng nhập, như khoá SSH hoặc thông tin AWS",
    "E1": "skill gửi dữ liệu tới một địa chỉ bên ngoài, có thể là telemetry hợp lệ hoặc rò rỉ dữ liệu",
    "E2": "code quét biến môi trường để tìm khoá bí mật, có thể gom thông tin đăng nhập không liên quan",
    "SC2": "skill tải mã từ xa rồi chạy, bỏ qua bước xem mã và có thể đưa mã độc vào",
    "SC3": "code có đoạn mã hoá (base64, hex) rồi chạy, thường dùng để giấu chức năng độc hại",
    "TM2": "các lệnh công cụ được nối với nhau để vượt giới hạn của từng lệnh riêng lẻ",
    "AST1": "code gọi exec() để chạy lệnh được dựng lúc chạy",
    "AST5": "code gọi os.system() hoặc một hàm chạy lệnh hệ điều hành khác",
    "AST8": "chuỗi gọi lệnh nguy hiểm được ghi nhận trong code",
    "TT5": "dữ liệu từ đầu vào bên ngoài đi tới lệnh thực thi code hoặc lệnh hệ điều hành",
    "YR1": "khớp một mẫu mã độc đã biết, như shell ngược, cửa hậu hoặc mã tống tiền",
    "RA2": "skill tự thiết lập để chạy lại qua nhiều phiên, như cron job hoặc file khởi động",
    # install_check: files that run by themselves. Each sentence says when.
    "install:setup-py": "setup.py tự chạy lệnh hoặc mã riêng khi cài gói bằng pip",
    "install:binding-gyp": "binding.gyp tự chạy lệnh khi biên dịch lúc cài gói npm",
}
_AUTORUN_TEXT = {
    "vscode-folder-open": "lệnh tự chạy khi mở thư mục bằng VS Code",
    "devcontainer": "lệnh tự chạy khi mở repo bằng Dev Container hoặc Codespaces",
    "envrc": "lệnh tự chạy khi vào thư mục bằng terminal có direnv đã cho phép",
    "claude-hook": "hook tự chạy lệnh khi Claude Code làm việc với dự án hoặc plugin này",
}
for _name, _text in _AUTORUN_TEXT.items():
    RULE_TEXT[f"autorun:{_name}"] = _text
    RULE_TEXT[f"autorun:{_name}-network"] = f"{_text}, và lệnh này gọi mạng"


def explain_note(finding: Finding) -> str:
    """One Vietnamese sentence for a note: what the finding is, and why it does not change the label.

    The reason is taken from the finding's own numbers (confidence, severity), so it is always true
    for that finding. It is never a guess about the project.
    """
    severity = finding.severity if finding.severity in _SEVERITY_RANK else "UNKNOWN"
    if finding.scanner == AGENT_SCANNER and finding.message.strip():
        # An agent-added concern: the agent's own Vietnamese sentence is the meaning, not a generic kind.
        return f"Agent ({severity}): {finding.message.strip().rstrip('.')}. Không đổi nhãn vì {_why_no_change(finding, severity)}."
    what = RULE_TEXT.get(finding.rule_id) or KIND_TEXT.get(finding.kind, KIND_TEXT[KIND_OTHER])
    return f"{finding.rule_id} ({severity}): {what}. Không đổi nhãn vì {_why_no_change(finding, severity)}."


def _why_no_change(finding: Finding, severity: str) -> str:
    if _rank(finding) >= _SEVERITY_RANK["HIGH"] and finding.confidence is not None and not _confident(finding):
        confidence = f"{finding.confidence:.2f}".replace(".", ",")
        return f"độ tin cậy {confidence} thấp hơn ngưỡng {str(CONFIDENCE_MIN).replace('.', ',')}"
    return f"mức {severity} của loại này không đủ để đổi nhãn"


def explain_reason(finding: Finding) -> str:
    """One Vietnamese sentence for a finding that changed the label: what it is, and that it is one reason."""
    severity = finding.severity if finding.severity in _SEVERITY_RANK else "UNKNOWN"
    what = RULE_TEXT.get(finding.rule_id) or KIND_TEXT.get(finding.kind, KIND_TEXT[KIND_OTHER])
    return f"{finding.rule_id} ({severity}): {what}. Đây là một lý do ra nhãn này."


def _scanned_line(result: ScanResult) -> str:
    version = result.version or "phiên bản không rõ"
    count = len(result.coverage.scanned)
    state = "đầy đủ" if result.coverage.complete and result.status == STATUS_OK else "chưa đầy đủ"
    return f"{result.scanner} {version}: {count} thành phần, {state}"


def _evidence_line(finding: Finding) -> str:
    where = finding.file or "(không rõ file)"
    if finding.line is not None:
        where = f"{where}:{finding.line}"
    return f"[{finding.severity}] {where}: {finding.message}"
