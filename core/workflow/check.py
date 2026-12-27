"""The check workflow: fetch one repo, scan it, investigate the strongest warning, decide, record.

Every step writes to the run log through EventStore and nothing else. When the user stops
the run first, run.finished(stopped) is already in the log; the next write here raises
ConflictError and this worker returns without writing anything more.

Steps: fetch -> scan -> investigate (only when there is a warning) -> verdict.
Scanners that cannot run are recorded as errors and the label falls back to INSUFFICIENT,
never to a clean result.
"""

from __future__ import annotations

import secrets
import shutil
import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path

from core.events import EventStore
from core.events.store import ConflictError
from core.harness.agent import AgentPromptError, load_agent_prompt
from core.harness.claude_cli import DEFAULT_MODEL, ClaudeCli
from core.harness.escalation import escalate
from core.harness.loop import Investigation, Limits, Mode, Warning, investigate
from core.harness.run import pick_warning
from core.harness.tools import ReadOnlyTools
from core.scanners.base import SEVERITIES, STATUS_OK, Finding, ScanResult
from core.scanners.install_check import InstallCheckScanner
from core.scanners.skillspector import SkillSpectorScanner
from core.verdict import decide
from core.verdict.verdict import tier_of
from core.workflow.fetch import FetchError, SourceInfo, fetch_source

SUMMARY_MAX = 200
LIST_MAX = 200
FINDINGS_LOGGED_MAX = 200
SCAN_TIMEOUT = 300.0
INVESTIGATION_LIMITS = Limits(max_turns=20, max_seconds=600.0)

# What this workflow never looks at. Always shown on the result page, next to the label.
NOT_SCANNED_ALWAYS = (
    "chạy thử: không chạy mã của dự án",
    "thư viện phụ thuộc: không cài và không quét",
    "file nhị phân: không đọc nội dung",
    "lịch sử commit: không quét",
)

Fetcher = Callable[[str, Path], SourceInfo]
Investigator = Callable[[Warning, Path, Path], Investigation | None]


@dataclass(frozen=True)
class RunRef:
    run_id: str
    trace_id: str
    source_url: str
    kind: str


def default_scanners() -> list:
    return [InstallCheckScanner(), SkillSpectorScanner()]


def real_investigator(warning: Warning, source: Path, trace_path: Path) -> Investigation | None:
    """Run the investigation with the local claude CLI. Returns None when the CLI is not installed."""
    if shutil.which("claude") is None:
        return None
    agent = load_agent_prompt()  # AgentPromptError propagates; the caller records it
    model = ClaudeCli(model=DEFAULT_MODEL)
    trace_path.parent.mkdir(parents=True, exist_ok=True)
    return investigate(
        warning,
        ReadOnlyTools(source),
        model,
        INVESTIGATION_LIMITS,
        mode=Mode.EXECUTE,
        trace_path=trace_path,
        provenance=model.provenance(),
        agent=agent,
    )


def run_check(
    store: EventStore,
    ref: RunRef,
    *,
    runs_dir: Path,
    fetch: Fetcher = fetch_source,
    scanners: list | None = None,
    investigator: Investigator = real_investigator,
    scan_timeout: float = SCAN_TIMEOUT,
) -> None:
    """Run the whole check. Never raises; the outcome is in the run log."""
    emitter = _Emitter(store, ref)
    try:
        _check(emitter, ref, runs_dir / ref.run_id, fetch, scanners or default_scanners(), investigator, scan_timeout)
    except ConflictError:
        return  # the run was stopped or finished elsewhere; that write is the outcome
    except Exception as exc:  # internal error: record the type only, no traceback or paths
        try:
            emitter.finish("failed", f"lỗi nội bộ: {type(exc).__name__}")
        except ConflictError:
            return


def _check(
    em: "_Emitter",
    ref: RunRef,
    run_dir: Path,
    fetch: Fetcher,
    scanners: list,
    investigator: Investigator,
    scan_timeout: float,
) -> None:
    source = run_dir / "source"
    notes: list[str] = []  # shown next to the label under "chưa quét"

    # 1. fetch
    started = time.monotonic()
    em.step_started("fetch")
    try:
        info = fetch(ref.source_url, source)
    except FetchError as exc:
        em.step_finished("fetch", "failed", started)
        em.finish("failed", str(exc))
        return
    em.event("source.fetched", {"commit": info.commit, "files": info.files, "total_bytes": info.total_bytes})
    em.step_finished("fetch", "done", started)

    # 2. scan
    started = time.monotonic()
    em.step_started("scan")
    results: list[ScanResult] = []
    for scanner in scanners:
        result = scanner.run(source, timeout=scan_timeout)
        results.append(result)
        em.scanner_finished(result)
    all_findings = [f for r in results for f in r.findings]
    for finding in all_findings[:FINDINGS_LOGGED_MAX]:
        em.finding_added(finding, all_findings)
    if len(all_findings) > FINDINGS_LOGGED_MAX:
        notes.append(f"chỉ ghi {FINDINGS_LOGGED_MAX} trên {len(all_findings)} phát hiện vào nhật ký")
    em.step_finished("scan", "done", started)

    # 3. investigate, only when a scanner raised a warning
    started = time.monotonic()
    em.step_started("investigate")
    warning = pick_warning(all_findings)
    if warning is None:
        em.step_finished("investigate", "skipped", started)
    else:
        inv: Investigation | None = None
        try:
            inv = investigator(warning, source, run_dir / "agent" / "trace.jsonl")
        except AgentPromptError as exc:
            notes.append(f"agent điều tra: không chạy, {_short(str(exc))}")
        except Exception as exc:  # a model or tool failure must not hide the scan result
            notes.append(f"agent điều tra: lỗi {type(exc).__name__}, kết luận chỉ dựa trên máy quét")
        else:
            if inv is None:
                notes.append("agent điều tra: không chạy, chưa cài claude CLI")
        if inv is None:
            em.step_finished("investigate", "skipped", started)
        else:
            em.event("agent.finished", {"agent": "investigator", "stop_reason": inv.stop_reason.value, "turns": inv.turns})
            if inv.status == "completed":
                tools = ReadOnlyTools(source)
                merged = escalate(all_findings, inv.agent_findings, lambda rel: _is_file(tools, rel))
                for finding in merged.findings:
                    if finding.scanner == "agent":
                        em.finding_added(finding, merged.findings)
                all_findings = merged.findings
                results = _with_findings(results, all_findings)
            else:
                notes.append(f"agent điều tra dừng sớm ({inv.stop_reason.value}), kết luận có thể chưa đủ")
            em.step_finished("investigate", "done", started)

    # 4. decide and record
    started = time.monotonic()
    em.step_started("verdict")
    verdict = decide(results)
    verdict.not_scanned.extend(NOT_SCANNED_ALWAYS)
    verdict.not_scanned.extend(notes)
    em.event(
        "verdict.decided",
        {
            "label": verdict.label.value,
            "scanned": _cap(verdict.scanned),
            "not_scanned": _cap(verdict.not_scanned),
            "errors": _cap(verdict.errors),
        },
    )
    em.step_finished("verdict", "done", started)
    em.finish("done", "hoàn tất")


def _with_findings(results: list[ScanResult], findings: list[Finding]) -> list[ScanResult]:
    """Put the merged findings on the first result. decide() reads findings from all results
    together, so the label does not depend on which result holds them."""
    if not results:
        return results
    head = replace(results[0], findings=list(findings))
    return [head, *(replace(r, findings=[]) for r in results[1:])]


def _is_file(tools: ReadOnlyTools, rel: str) -> bool:
    try:
        return tools.resolve(rel).is_file()
    except Exception:  # any refusal means the file is not usable
        return False


def _cap(lines: list[str]) -> list[str]:
    return [_short(line) for line in lines[:LIST_MAX]]


def _short(text: str) -> str:
    text = " ".join(text.split())
    return text if len(text) <= SUMMARY_MAX else text[: SUMMARY_MAX - 1] + "…"


def _ms(started: float) -> int:
    return int((time.monotonic() - started) * 1000)


class _Emitter:
    def __init__(self, store: EventStore, ref: RunRef) -> None:
        self.store = store
        self.ref = ref

    def event(self, type: str, data: dict, actor: str = "workflow") -> None:
        self.store.append(
            run_id=self.ref.run_id,
            type=type,
            actor=actor,
            data=data,
            trace_id=self.ref.trace_id,
            span_id=secrets.token_hex(8),
        )

    def step_started(self, step: str) -> None:
        self.event("step.started", {"step": step})

    def step_finished(self, step: str, status: str, started: float) -> None:
        self.event("step.finished", {"step": step, "status": status, "duration_ms": _ms(started)})

    def scanner_finished(self, result: ScanResult) -> None:
        gaps = [_short(f"{g.item}: {g.reason}") for g in result.coverage.gaps]
        if result.status != STATUS_OK and result.error and not gaps:
            gaps = [_short(result.error)]
        self.event(
            "scanner.finished",
            {
                "scanner": result.scanner,
                "version": (result.version or "unknown")[:64],
                "status": result.status,
                "duration_ms": int(result.duration_seconds * 1000),
                "scanned_count": len(result.coverage.scanned),
                "gaps": gaps[:LIST_MAX],
            },
            actor=f"scanner:{result.scanner}",
        )

    def finding_added(self, finding: Finding, findings: list[Finding]) -> None:
        severity = finding.severity if finding.severity in SEVERITIES else "UNKNOWN"
        self.event(
            "finding.added",
            {
                "scanner": finding.scanner[:64],
                "rule_id": finding.rule_id[:128],
                "severity": severity,
                "kind": finding.kind[:64],
                "tier": tier_of(finding, findings),
                "file": _short(finding.file) if finding.file else None,
                "line": finding.line if finding.line and finding.line >= 1 else None,
            },
            actor=f"scanner:{finding.scanner}" if finding.scanner != "agent" else "agent:investigator",
        )

    def finish(self, status: str, reason: str) -> None:
        self.event("run.finished", {"status": status, "reason": _short(reason)})
