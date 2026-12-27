"""Turn scanner results into one label. Code decides the label; no language model is involved.

Rules are checked in order and the first match wins:
  1. Not recommended: a known-malicious package; a HIGH/CRITICAL download-and-run or
     data-exfiltration finding that names a file and a line; or a credential-access
     finding and a data-exfiltration finding on the same file and line (any severity).
  2. Review: any finding at all. A LOW finding still means the reader should look,
     so it can never produce the no-issues label.
  3. Insufficient information: a scanner failed or timed out, a scan is incomplete,
     no scanner ran, or the input language is not supported. This applies even when
     no finding was reported, so a partial scan never reads as "no issues seen".
  4. No issues seen in the part that was scanned (no findings, complete scans only).

The label set has no "safe" value on purpose.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum

from core.scanners.base import (
    KIND_CREDENTIAL_ACCESS,
    KIND_DATA_EXFILTRATION,
    KIND_DOWNLOAD_AND_RUN,
    KIND_MALICIOUS_PACKAGE,
    STATUS_OK,
    Finding,
    ScanResult,
)


class Label(str, Enum):
    NOT_RECOMMENDED = "Không nên cài"
    REVIEW = "Cần xem kỹ"
    INSUFFICIENT = "Chưa đủ thông tin"
    NO_ISSUES_SEEN = "Chưa thấy vấn đề trong phần đã quét"


_BLOCKING_KINDS = {KIND_DOWNLOAD_AND_RUN, KIND_DATA_EXFILTRATION}
_HIGH_OR_WORSE = {"HIGH", "CRITICAL"}


@dataclass
class Verdict:
    label: Label
    evidence: list[str] = field(default_factory=list)
    scanned: list[str] = field(default_factory=list)
    not_scanned: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


def decide(results: list[ScanResult], unsupported: list[str] | None = None) -> Verdict:
    """Return the label and the coverage lists for a set of scanner results.

    unsupported lists reasons the input could not be fully handled (for example a language
    the scanners do not cover). Any entry forces at least INSUFFICIENT.
    """
    unsupported = unsupported or []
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
    errors = [f"{r.scanner}: {r.error}" for r in results if r.error]
    evidence = [_evidence_line(f) for f in findings]

    label = _label(results, findings, unsupported)
    return Verdict(
        label=label,
        evidence=evidence,
        scanned=scanned,
        not_scanned=not_scanned,
        errors=errors,
    )


def _label(results: list[ScanResult], findings: list[Finding], unsupported: list[str]) -> Label:
    if any(_is_blocking(f) for f in findings) or _has_credential_exfiltration_pair(findings):
        return Label.NOT_RECOMMENDED
    if findings:
        return Label.REVIEW
    if not results or unsupported:
        return Label.INSUFFICIENT
    if any(r.status != STATUS_OK or not r.coverage.complete for r in results):
        return Label.INSUFFICIENT
    return Label.NO_ISSUES_SEEN


def _is_blocking(finding: Finding) -> bool:
    if finding.kind == KIND_MALICIOUS_PACKAGE:
        return True
    return (
        finding.kind in _BLOCKING_KINDS
        and finding.severity in _HIGH_OR_WORSE
        and finding.file is not None
        and finding.line is not None
    )


def _has_credential_exfiltration_pair(findings: list[Finding]) -> bool:
    """True when one file and line both reads credentials and sends data out."""
    kinds_by_place: dict[tuple[str, int], set[str]] = {}
    for f in findings:
        if f.file is None or f.line is None:
            continue
        kinds_by_place.setdefault((f.file, f.line), set()).add(f.kind)
    return any(
        {KIND_CREDENTIAL_ACCESS, KIND_DATA_EXFILTRATION} <= kinds
        for kinds in kinds_by_place.values()
    )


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
