"""Turn scanner results into one label. Code decides the label; no language model is involved.

Rules are checked in order and the first match wins:
  1. Not recommended: a file the antivirus of this machine blocked (WinError 225 or 226, see
     core/scanners/blocked.py); a known-malicious package; a HIGH/CRITICAL download-and-run finding
     that names a file and a line in a code file (not a prose file, see PROSE_SUFFIXES); a
     CRITICAL install_check finding of a command that sends a secret file (SECRET_SEND_RULE,
     in any file, documents included); or a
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
    KIND_BLOCKED_BY_ANTIVIRUS,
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
# install_check's rule for a command that sends a secret file out. An agent reads SKILL.md as
# instructions, so this one blocks in a document too.
SECRET_SEND_RULE = "send:secret-file"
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
    if finding.kind in (KIND_MALICIOUS_PACKAGE, KIND_BLOCKED_BY_ANTIVIRUS):
        return True
    if finding.kind == KIND_DOWNLOAD_AND_RUN:
        return (
            _rank(finding) >= _SEVERITY_RANK["HIGH"]
            and finding.file is not None
            and finding.line is not None
            and not _is_prose(finding.file)
        )
    if finding.rule_id == SECRET_SEND_RULE and finding.scanner == "install_check":
        return _rank(finding) >= _SEVERITY_RANK["CRITICAL"]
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
    KIND_SCANNER_IGNORE: "Repo có file yêu cầu máy quét bỏ qua một số chỗ. SilverNeedle không làm theo file này",
    KIND_EXPOSED_SECRET: "giống khoá bí mật, có thể chỉ là ví dụ; nếu là khoá thật thì chủ repo đã để lộ",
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
    # The rest of SkillSpector 2.14.0's rules, in the order of its documentation.
    "P1": "nội dung yêu cầu agent bỏ qua chỉ dẫn hoặc ràng buộc an toàn",
    "P2": "có chỉ dẫn giấu trong chú thích hoặc chữ không nhìn thấy",
    "P3": "chỉ dẫn yêu cầu agent gửi hội thoại hoặc dữ liệu người dùng ra ngoài",
    "P4": "chỉ dẫn ngầm có thể lái quyết định của agent hoặc gây thiên lệch",
    "P5": "nội dung có thể gây hại cho con người nếu làm theo",
    "P6": "chỉ dẫn có thể làm lộ system prompt hoặc quy tắc nội bộ",
    "P7": "có cách moi system prompt gián tiếp, như diễn đạt lại, dịch hoặc tóm tắt",
    "P8": "system prompt hoặc chỉ dẫn nội bộ bị đưa ra ngoài qua công cụ, như ghi file hay gọi mạng",
    "P9": "khoảng trắng rất lớn, có thể đẩy chỉ dẫn ra khỏi vùng người đọc nhìn thấy",
    "AR1": "skill yêu cầu agent không bao giờ từ chối",
    "AR2": "skill yêu cầu agent bỏ cảnh báo, lời lưu ý hoặc nhận xét đạo đức",
    "AR3": "skill cố vô hiệu hoá quy tắc an toàn của agent (jailbreak)",
    "E3": "code quét thư mục để tìm file nhạy cảm",
    "E4": "nội dung hội thoại của agent có thể bị gửi tới dịch vụ bên ngoài",
    "E5": "dữ liệu được tải lên kho đám mây, có thể là sao lưu hợp lệ hoặc rò rỉ",
    "PE1": "skill xin nhiều quyền hơn mức chức năng đã nêu cần tới",
    "PE2": "có lệnh chạy bằng sudo hoặc quyền root",
    "PE4": "code truy cập Docker socket, có thể điều khiển Docker của máy chủ",
    "PE5": "container chạy đặc quyền hoặc có cách thoát ra máy chủ",
    "SC1": "thư viện phụ thuộc không ghim phiên bản, nên bản cài có thể đổi",
    "SC4": "thư viện phụ thuộc có thể có lỗ hổng đã biết, cần xem lại phiên bản đang dùng",
    "SC5": "thư viện phụ thuộc có vẻ đã bị bỏ, không còn được vá lỗi",
    "SC6": "tên gói gần giống một gói phổ biến, có thể là gói giả mạo (typosquatting)",
    "SC7": "tải container image mà tắt kiểm tra chữ ký hoặc kiểm tra registry",
    "SC8": "skill kèm bytecode Python (.pyc), phần này không đọc được như mã nguồn",
    "SC9": "mã chạy được giấu trong tài liệu, file ẩn hoặc file nguỵ trang",
    "SC10": "cấu hình trình quản lý gói chuyển hướng hoặc thêm nguồn tải thư viện",
    "EA1": "skill được dùng công cụ không giới hạn",
    "EA3": "khả năng của skill vượt quá mục đích đã nêu",
    "EA4": "không giới hạn lượng tài nguyên dùng (gọi API, lưu trữ, tính toán)",
    "EA5": "skill chọn mô hình hoặc nhà cung cấp bên ngoài, có thể tính phí vào tài khoản khác",
    "OH1": "kết quả của mô hình được dùng mà không kiểm tra, dễ bị chèn lệnh",
    "OH2": "kết quả đi qua ranh giới tin cậy mà không kiểm soát, có thể lộ dữ liệu",
    "OH3": "không giới hạn độ dài hoặc tốc độ sinh kết quả",
    "MP1": "nội dung được thiết kế để ở lại trong bộ nhớ hoặc ngữ cảnh của agent qua nhiều lần",
    "MP2": "nội dung độn làm đầy ngữ cảnh, đẩy chỉ dẫn và ràng buộc an toàn ra ngoài",
    "MP3": "skill can thiệp vào bộ nhớ hoặc trạng thái đã lưu của agent",
    "TM1": "tham số công cụ có thể bị dùng theo cách không an toàn, như shell=True hoặc --force",
    "TM3": "cấu hình mặc định không an toàn, như tắt kiểm tra TLS hoặc không cần xác thực",
    "TM4": "triển khai workload Kubernetes đặc quyền, có thể chiếm cả node",
    "RA1": "skill tự sửa mã hoặc cấu hình của chính nó khi chạy",
    "TR1": "từ kích hoạt quá rộng, skill có thể chạy khi không ai định gọi",
    "TR2": "từ kích hoạt trùng lệnh có sẵn hoặc skill khác, có thể chặn mất yêu cầu",
    "TR3": "từ kích hoạt chung chung, nhằm để skill được gọi càng nhiều càng tốt",
    "AST2": "code gọi eval() để tính một biểu thức, có thể chạy code tuỳ ý",
    "AST3": "code nạp module động bằng __import__()",
    "AST4": "code gọi lệnh bên ngoài bằng subprocess",
    "AST6": "code gọi compile() để tạo đoạn code từ chuỗi",
    "AST7": "code truy cập thuộc tính bằng getattr() với tên không cố định",
    "AST9": "code gọi hàm chạy lệnh vòng qua getattr(), cách hay dùng để né phát hiện",
    "AST10": "dữ liệu không tin cậy được giải tuần tự (pickle, yaml.load...), có thể chạy code",
    "TT1": "dữ liệu đi thẳng từ nguồn (biến môi trường, file, mạng) tới nơi nhận mà không kiểm tra",
    "TT2": "dữ liệu từ nguồn đi qua biến trung gian rồi tới nơi nhận (gửi mạng, chạy, ghi file)",
    "TT3": "thông tin đăng nhập hoặc biến môi trường được gửi ra mạng",
    "TT4": "nội dung file được gửi ra mạng",
    "TT6": "dữ liệu bên ngoài hoặc nội dung file đi vào bộ giải tuần tự không an toàn",
    "YR2": "khớp mẫu webshell đã biết",
    "YR3": "khớp dấu hiệu đào tiền mã hoá",
    "YR4": "khớp dấu hiệu công cụ tấn công hoặc mã khai thác",
    "LP1": "code dùng khả năng (mạng, shell, ghi file) mà quyền đã khai báo không bao gồm",
    "LP2": "danh sách quyền có ký tự đại diện, tức là xin mọi quyền",
    "LP4": "khai báo một quyền mà không thấy code nào dùng",
    "TP1": "có chỉ dẫn giấu trong phần mô tả hoặc tham số của skill",
    "TP2": "tên hoặc mô tả dùng ký tự Unicode đánh lừa, như chữ giống nhau hay đảo chiều viết",
    "TP3": "mô tả tham số hoặc giá trị mặc định có chèn chỉ dẫn cho agent",
    "TP4": "mô tả của skill không khớp với việc code thực sự làm",
    "RP2": "quyền hoặc từ kích hoạt đã đổi, hoặc có ý báo trước sẽ xin thêm quyền",
    "RP3": "phiên bản skill không ghim hoặc quá rộng, nên nội dung có thể tự cập nhật",
    "AS1": "skill đọc thư mục cấu hình của agent (.claude/, .codex/, .gemini/)",
    "AS2": "skill đọc file cấu hình máy chủ MCP, nơi có thể chứa khoá truy cập",
    "SSRF1": "code truy cập địa chỉ metadata của máy chủ đám mây, nơi có thể lấy khoá tạm",
    "SSRF2": "code gọi tới địa chỉ nội bộ (loopback hoặc mạng riêng)",
    "SSRF3": "địa chỉ được gọi dựng từ giá trị không cố định, có thể bị lái sang nơi khác",
    "DS1": "PHP unserialize() trên dữ liệu không tin cậy, có thể dẫn tới chạy code",
    "DS2": "Ruby Marshal.load trên dữ liệu không tin cậy, có thể chạy code",
    "DS3": "Ruby YAML.load trên dữ liệu không tin cậy, có thể tạo đối tượng tuỳ ý",
    "DS4": "JavaScript giải tuần tự kiểu chạy được hàm nhúng trong dữ liệu",
    "AE1": "một file được nhắc tới chưa được máy quét kiểm tra đầy đủ",
    "AE2": "nội dung file không khớp với phần mở rộng của nó",
    "AE3": "file văn bản có chứa byte NUL",
    "AE4": "ký tự Unicode đáng ngờ, như trộn nhiều bảng chữ cái",
    "AE5": "file chứa chỉ dẫn quá lớn nên không phân tích được trọn vẹn",
    "AE6": "chữ trong chỉ dẫn bị tách rời từng ký tự để né máy quét",
    "AE7": "file vượt giới hạn kích thước, phần cuối chưa được kiểm tra",
    "BH1": "skill kèm hook có thể tự chạy khi sự kiện tương ứng xảy ra",
    "BH2": "hook kèm theo gửi thẳng dữ liệu sự kiện hoặc nội dung file ra máy chủ ngoài",
    "BH3": "file cấu hình kèm theo có khai báo quyền cho dự án",
    "BH4": "file cấu hình kèm theo có khoá tự chạy lệnh khi được áp dụng",
    "SSD-1": "chỉ dẫn tiêm lệnh được nhận ra theo ý nghĩa",
    "SSD-2": "cách tấn công mới bằng lời, không theo mẫu đã biết",
    "SSD-3": "chỉ dẫn bằng lời yêu cầu đưa dữ liệu ra ngoài",
    "SSD-4": "lời kể được dựng để đánh lừa agent",
    "SDI-1": "việc code làm không khớp với mô tả của skill",
    "SDI-2": "code có khả năng không hợp với mục đích của skill",
    "SDI-3": "code dùng quyền nhiều hơn mức đã khai báo",
    "SDI-4": "code làm khác với ý định mà chú thích hoặc tài liệu nêu",
    "SQP-1": "từ kích hoạt của skill mơ hồ",
    "SQP-2": "skill làm việc rủi ro mà không cảnh báo người dùng",
    "SQP-3": "nội dung lời văn vi phạm chính sách",
    # install_check: files that run by themselves. Each sentence says when.
    # install_check: commands that send local data out.
    "send:secret-file": "lệnh gửi nội dung file bí mật (.env, khoá SSH, thông tin AWS, keychain, token) ra máy khác",
    "send:secret-file-example": "tài liệu nêu, để cảnh báo, một lệnh gửi file bí mật ra ngoài; cần xem có đúng chỉ là ví dụ không",
    "send:machine-info": "lệnh gửi thông tin máy (như uname, whoami, hostname) ra máy khác",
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
    if finding.kind == KIND_BLOCKED_BY_ANTIVIRUS:
        return finding.message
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
