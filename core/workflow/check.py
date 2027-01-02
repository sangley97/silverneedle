"""The check workflow: fetch one repo, scan it, investigate the strongest warning, decide, record.

Every step writes to the run log through EventStore and nothing else. When the user stops
the run first, run.finished(stopped) is already in the log; the next write here raises
ConflictError and this worker returns without writing anything more.

A scanner that timed out, and a worker that ran out of turns or time, is run again once with that limit
doubled (the rule is core.harness.runstore.replan_change). plan.replanned is written before the rerun, and
only the last run counts. Nothing else is replanned, and nothing is replanned after the user stopped.

A run that the app cut off when it closed can be continued (core/workflow/resume.py): run_check sees the
run.resumed event, downloads the same commit again, reads back what is finished without writing it again, and
does the rest.

Steps: fetch -> scan -> gate -> investigate (only when there is a warning) -> verdict -> summary -> trust -> guide.
The investigation is routed by code (core/orchestrator): one worker per warning location, at most MAX_WORKERS,
all sharing one Budget. Only completed workers are merged, and they can only raise a warning. The summary of a
split check (summary.published) comes after the label and never changes it.
The trust step comes after the label and only records facts about the source (source.trust). Its failure
marks the step skipped; neither the label nor any agent reads it.
The gate after the scan stops the run (step.finished failed, run.finished failed) when the scan output
is malformed; no later step reads it. An investigation that does not finish writes handoff.requested
for a person, and the label stays at least INSUFFICIENT.
Scanners that cannot run are recorded as errors and the label falls back to INSUFFICIENT,
never to a clean result.

A file the antivirus of this machine blocked (core/scanners/blocked.py) is a finding of its own that gives
the heaviest label. Every file is opened once after the download and again after the scanners; the agents'
tools record a block they meet later. Once a block is known no guide is written.
"""

from __future__ import annotations

import os
import re
import secrets
import shutil
import threading
import time
from typing import Any
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, replace
from pathlib import Path, PurePosixPath

from core.events import EventStore
from core.events.store import ConflictError
from core.guide.brief import GuideInput, GuideResult
from core.guide.run import RULES_VERSION, real_guide, record_guide
from core.harness.agent import AgentPromptError, load_agent_prompt
from core.harness.budget import Budget
from core.harness.claude_cli import DEFAULT_MODEL, ClaudeCli, ModelError, ModelReply
from core.harness.loop import Investigation, Limits, Mode, Warning, investigate
from core.harness.runstore import fresh_plan_fields, replan_change
from core.harness.tools import ReadOnlyTools
from core.orchestrator.aggregate import Aggregate, Item, aggregate, items_from
from core.orchestrator.dispatch import MAX_WORKERS, Dispatch, Outcome, WorkerRun, dispatch, merge
from core.orchestrator.route import ROUTE_FALLBACK, ROUTE_SPLIT, Route, route
from core.scanners.base import (
    KIND_BLOCKED_BY_ANTIVIRUS,
    KIND_EXPOSED_SECRET,
    SEVERITIES,
    STATUS_ERROR,
    STATUS_OK,
    STATUS_TIMEOUT,
    Coverage,
    Finding,
    Gap,
    ScanResult,
)
from core.scanners.blocked import BlockedFiles, blocked_line, is_blocked, relative_to
from core.scanners.gitleaks import GitleaksScanner, mask_secrets
from core.scanners.install_check import InstallCheckScanner
from core.scanners.osv import OsvScanner
from core.scanners.skillspector import SkillSpectorScanner
from core.verdict import decide
from core.trust import check_trust
from core.verdict.verdict import explain_note, explain_reason, tier_of
from core.workflow.fetch import FetchError, SourceInfo, fetch_source, remove_tree
from core.workflow.resume import (
    History,
    SavedState,
    StateUnusable,
    investigation_outcome,
    known_run,
    pinned_url,
)

SUMMARY_MAX = 200
LIST_MAX = 200
GATE_PROBLEMS_MAX = 3
KNOWN_SCAN_STATUSES = (STATUS_OK, STATUS_ERROR, STATUS_TIMEOUT)
DRIVE_PREFIX = re.compile(r"^[A-Za-z]:")
FINDINGS_LOGGED_MAX = 200
BLOCKED_SCAN_ERROR = "dừng vì phần mềm diệt virus chặn một file"
SCAN_TIMEOUT = 300.0
INVESTIGATION_LIMITS = Limits(max_turns=20, max_seconds=600.0)  # per worker
BUDGET_MAX_TURNS = 36  # model replies of all workers and the summary of one check
BUDGET_MAX_TOKENS = 300_000
MAX_WORKER_CALLS = 3  # claude calls of workers and summaries at one time, across every run of this process
SUMMARY_FINDINGS_MAX = 20
_SEVERITY_ORDER = {"CRITICAL": 4, "HIGH": 3, "MEDIUM": 2, "UNKNOWN": 2, "LOW": 1}
_CALL_SLOTS = threading.BoundedSemaphore(MAX_WORKER_CALLS)

# What this workflow never looks at. Always shown on the result page, next to the label.
NOT_SCANNED_ALWAYS = (
    "chạy thử: không chạy mã của dự án",
    "thư viện phụ thuộc: chỉ tra phiên bản ghi trong file, không cài và không đọc mã thư viện",
    "file nhị phân: không đọc nội dung",
    "lịch sử commit: không quét",
)

Fetcher = Callable[[str, Path], SourceInfo]
Investigator = Callable[[Warning, Path, Path, "Observer"], Investigation | None]
GuideRunner = Callable[[GuideInput, Path, "Observer"], GuideResult]
# (outcome, items, observer) -> the summary of a split check, or None when no model is available
Summarizer = Callable[[Outcome, list[Item], "Observer"], Aggregate | None]
# (source_url, checkout, cache_dir, cancelled) -> the data of source.trust
TrustRunner = Callable[[str, Path, Path, Callable[[], bool]], dict]
TRUST_CACHE_DIR = "_trust-cache"  # under runs_dir, outside every checkout
LFS_NOTE_LIMIT = 20
MAX_CONCURRENT_RUNS = 2  # more runs than this wait in a queue; a queued run writes nothing until it starts
QUEUE_POLL_SECONDS = 0.5
SKILL_FILE = "SKILL.md"
SKILLS_LISTED_MAX = 100  # the event lists at most this many skill folders; skills_total has the full count
SKILL_NOTE_LIMIT = 20
_SLOTS = threading.BoundedSemaphore(MAX_CONCURRENT_RUNS)


class _Stopped(BaseException):
    """Raised at a check point once the user has stopped the run. BaseException so that no
    `except Exception` in the investigation or the scanners can swallow it."""


@dataclass(frozen=True)
class RunRef:
    run_id: str
    trace_id: str
    source_url: str
    kind: str


def default_scanners() -> list:
    return [InstallCheckScanner(), SkillSpectorScanner(), GitleaksScanner(), OsvScanner()]


def real_investigator(warning: Warning, source: Path, trace_path: Path, observer: "Observer") -> Investigation | None:
    """Run the investigation with the local claude CLI. Returns None when the CLI is not installed."""
    if shutil.which("claude") is None:
        return None
    return run_investigation(warning, source, trace_path, observer, ClaudeCli(model=DEFAULT_MODEL))


def run_investigation(warning: Warning, source: Path, trace_path: Path, observer: "Observer", model: Any) -> Investigation:
    """The investigation with a given model. The trace carries the run's trace_id in its provenance."""
    agent = load_agent_prompt()  # AgentPromptError propagates; the caller records it
    trace_path.parent.mkdir(parents=True, exist_ok=True)
    return investigate(
        warning,
        observer.wrap_tools(ReadOnlyTools(source, blocked=observer.blocked)),
        observer.wrap_model(model),
        observer.limits,
        mode=Mode.EXECUTE,
        trace_path=trace_path,
        provenance={**model.provenance(), "trace_id": observer.trace_id},
        agent=agent,
        budget=observer.budget,
        resume=observer.resume,
        checkpoint=observer.checkpoint,
    )


def real_summarizer(outcome: Outcome, items: list[Item], observer: "Observer") -> Aggregate | None:
    """Summarise with the local claude CLI. Returns None when the CLI is not installed."""
    if shutil.which("claude") is None:
        return None
    model = observer.wrap_model(ClaudeCli(model=DEFAULT_MODEL))
    return aggregate(outcome, model, items=items, budget=observer.budget)


def real_trust(source_url: str, checkout: Path, cache_dir: Path, cancelled: Callable[[], bool]) -> dict:
    return check_trust(source_url, checkout, cache_dir=cache_dir, cancelled=cancelled)


def run_check(
    store: EventStore,
    ref: RunRef,
    *,
    runs_dir: Path,
    fetch: Fetcher = fetch_source,
    scanners: list | None = None,
    investigator: Investigator = real_investigator,
    guide: GuideRunner = real_guide,
    trust: TrustRunner = real_trust,
    scan_timeout: float = SCAN_TIMEOUT,
    slots: threading.BoundedSemaphore | None = None,
    summarizer: Summarizer | None = None,
) -> None:
    """Run the whole check. Never raises; the outcome is in the run log.

    At most MAX_CONCURRENT_RUNS checks run at once; the others wait for a slot. The downloaded
    source is deleted when the run ends, whatever the outcome; the events and the agent trace stay.
    """
    emitter = _Emitter(store, ref)
    run_dir = runs_dir / ref.run_id
    gate = slots or _SLOTS
    acquired = False
    state: SavedState | None = None
    try:
        history = History.from_events(store.run_events(ref.run_id))
        # Saved before the wait for a slot, so a run cut off while it waits can still be continued.
        state = SavedState.load(run_dir) if history.resumed else SavedState.new(run_dir)
        acquired = _acquire_slot(gate, emitter)
        if not acquired:
            return  # stopped while queued; run.finished(stopped) is already the outcome
        _check(emitter, ref, run_dir, fetch, scanners or default_scanners(), investigator, guide, trust, scan_timeout,
               summarizer or real_summarizer, history, state)
    except (_Stopped, ConflictError):
        return  # the run was stopped or finished elsewhere; that write is the outcome
    except StateUnusable as exc:
        emitter.finish("failed", str(exc))
    except Exception as exc:  # internal error: record the type only, no traceback or paths
        try:
            emitter.finish("failed", _failure_reason(exc, run_dir / "source"))
        except ConflictError:
            return
    finally:
        if acquired:
            gate.release()
        remove_tree(run_dir / "source")
        # A run that reached an end cannot be continued, so its state goes. When the app closes, nothing
        # here ends the run and the state stays.
        if state is not None:
            try:
                if store.run_status(ref.run_id) != "running":
                    state.delete()
            except Exception:  # a leftover file is harmless; the run's outcome is already written
                pass


def _failure_reason(exc: Exception, source: Path) -> str:
    """The reason of a run that ended on an error no step handled. Holds a path inside the checkout or none."""
    if isinstance(exc, OSError) and is_blocked(exc):
        return blocked_line(relative_to(source, exc.filename))
    return f"lỗi nội bộ: {type(exc).__name__}"


def _acquire_slot(gate: threading.BoundedSemaphore, em: "_Emitter") -> bool:
    """Wait for a free slot. Returns False if the run is stopped while it waits."""
    while not gate.acquire(timeout=QUEUE_POLL_SECONDS):
        if em.is_stopped():
            return False
    return True


def list_skills(source: Path) -> list[str]:
    """Folders that hold a regular SKILL.md, relative to the checkout ("." is the root), shallowest first.
    Only listed: the whole repo is always scanned, and each listed skill has its own check link."""
    return _skill_folders(source)


def _skill_folders(source: Path) -> list[str]:
    """Folders (relative, posix; "." for the root) that hold a regular SKILL.md, shallowest first."""
    found: list[str] = []
    for dirpath, dirnames, filenames in os.walk(source, followlinks=False):
        dirnames.sort()
        if SKILL_FILE in filenames:
            skill = Path(dirpath) / SKILL_FILE
            if not skill.is_symlink() and skill.is_file():
                found.append(Path(dirpath).relative_to(source).as_posix())
    return sorted(found, key=lambda rel: (0 if rel == "." else rel.count("/") + 1, rel))


def _check(
    em: "_Emitter",
    ref: RunRef,
    run_dir: Path,
    fetch: Fetcher,
    scanners: list,
    investigator: Investigator,
    guide: GuideRunner,
    trust: TrustRunner,
    scan_timeout: float,
    summarizer: Summarizer,
    history: History,
    state: SavedState,
) -> None:
    source = run_dir / "source"
    notes: list[str] = []  # shown next to the label under "chưa quét"
    incomplete: list[str] = []  # the agent should have finished but did not: label is at least INSUFFICIENT

    # 1. fetch
    em.check_stop()
    started = time.monotonic()
    fetched_before = "fetch" in history.done
    with em.muted(fetched_before):
        em.step_started("fetch")
    # A continued run downloads the commit that was scanned, never a newer one.
    url = ref.source_url if history.commit is None else pinned_url(ref.source_url, history.commit)
    try:
        info = fetch(url, source)
        if history.commit is not None and info.commit != history.commit:
            raise FetchError("GitHub trả về commit khác")
    except FetchError as exc:
        with em.muted(fetched_before):
            em.step_finished("fetch", "failed", started)
        again = "" if history.commit is None else "không tải lại được đúng commit đã quét, hãy quét lại: "
        em.finish("failed", again + str(exc))
        return
    # A link to a folder (/tree/<ref>/<dir>) scans only that folder. A repo link always scans the whole
    # repo, even when it holds several skills; the result page lists the skills for separate checks.
    scan_root = source / info.subdir if info.subdir else source
    blocked = BlockedFiles(scan_root)
    for rel in info.blocked:
        inside = relative_to(scan_root, source / rel)
        if inside or not rel:
            blocked.add(inside)
        else:
            notes.append(f"{blocked_line(rel)} (ngoài thư mục quét)")
    blocked.sweep(em.check_stop)  # before any scanner: the first read is when the antivirus answers
    all_skills = [] if info.subdir else list_skills(source)
    with em.muted(fetched_before):
        em.event("source.fetched", {"commit": info.commit, "files": info.files, "total_bytes": info.total_bytes,
                                    "skills": all_skills[:SKILLS_LISTED_MAX], "skills_total": len(all_skills)})
        state.save_commit(info.commit)
        em.step_finished("fetch", "done", started)
    notes.extend(_lfs_notes(info.lfs_pointers))
    if info.subdir:
        notes.append(f"chỉ quét thư mục {info.subdir}; phần còn lại của repo chưa xem")

    # 2. scan
    saved = state.scan() if "scan" in history.done else None
    if saved is None:
        results = _scan(em, scanners, scan_root, scan_timeout, history, state, blocked)
        if results is None:
            return
    else:
        results = saved
        # The download is new, so the lines with keys are hidden again before any agent reads it.
        mask_secrets(scan_root, [f for r in results for f in r.findings if f.kind == KIND_EXPOSED_SECRET])
    all_findings = [f for r in results for f in r.findings]
    for finding in all_findings:  # a continued run remembers a block even when the new download shows nothing
        if finding.kind == KIND_BLOCKED_BY_ANTIVIRUS:
            blocked.add(finding.file or "")
    if len(all_findings) > FINDINGS_LOGGED_MAX:
        notes.append(f"chỉ ghi {FINDINGS_LOGGED_MAX} trên {len(all_findings)} phát hiện vào nhật ký")

    # 3. investigate, only when a scanner raised a warning
    started = time.monotonic()
    investigated_before = "investigate" in history.done
    em.mute = investigated_before  # a finished step is rebuilt from the saved results, and not written again
    em.step_started("investigate")
    # No agent is sent to a blocked file: there is nothing it could read, and the label is decided already.
    readable = [f for f in all_findings if f.kind != KIND_BLOCKED_BY_ANTIVIRUS]
    chosen = route(readable, scan_complete=all(r.status == STATUS_OK for r in results))
    budget = Budget(max_turns=BUDGET_MAX_TURNS, max_tokens=BUDGET_MAX_TOKENS)
    if history.turns:  # what was spent before the app closed stays spent
        budget.charge(history.turns, history.tokens, history.usd)
    dispatched, not_run = _investigate(em, investigator, chosen, scan_root, run_dir / "agent", budget,
                                       history, state, blocked)
    em.check_stop()
    for reason in dict.fromkeys(not_run.values()):  # a missing CLI or agent file is one problem, not one per worker
        _hand_off(em, incomplete, f"agent điều tra: {reason}")
    for run in dispatched.sent:
        reason = None if run.index in not_run else _worker_problem(run, len(dispatched.sent))
        if reason:
            _hand_off(em, incomplete, reason)
    tools = ReadOnlyTools(scan_root)
    before = all_findings
    merged = merge(before, dispatched, lambda rel: _is_file(tools, rel))
    reported = sorted((f for run in dispatched.sent if run.investigation is not None
                       and run.investigation.status == "completed" for f in run.investigation.agent_findings),
                      key=lambda f: -_SEVERITY_ORDER.get(f.severity, 2))
    _record_raised(em, before, merged.findings, reported)
    for finding in merged.findings[len(before):]:
        em.finding_added(finding, merged.findings)
    all_findings = merged.findings
    results = _with_findings(results, all_findings)
    if dispatched.not_investigated:
        count = len(dispatched.not_investigated)
        why = chosen.reason if chosen.kind == ROUTE_FALLBACK else f"vượt trần {dispatched.cap} agent mỗi lượt"
        notes.append(f"{count} chỗ cảnh báo chưa được agent điều tra: {why}")
    investigated = any(run.investigation is not None for run in dispatched.sent)
    em.step_finished("investigate", "done" if investigated else "skipped", started)
    em.mute = False

    # 4. decide and record
    started = time.monotonic()
    em.mute = "verdict" in history.done
    em.step_started("verdict")
    results, all_findings = _add_blocked(em, results, blocked)
    _decide(em, results, incomplete, notes, blocked)
    em.step_finished("verdict", "done", started)
    em.mute = False

    # A split check gets a summary of what the workers found. It is written after the label and never feeds it.
    summary_passed = history.summary_published or history.trust_started
    if chosen.kind == ROUTE_SPLIT and investigated and not summary_passed:
        _run_summary(em, summarizer, Outcome(chosen, dispatched, merged, results), budget)

    # 5. trust, after the label is decided: facts about the source, for the reader only.
    if "trust" not in history.done:
        _run_trust(em, trust, ref.source_url, source, run_dir.parent / TRUST_CACHE_DIR)

    # 6. guide, after the label is decided. Its result is shown next to the label and never feeds it.
    if "guide" not in history.done:
        decided = blocked.paths()
        _run_guide(em, guide, GuideInput(source=scan_root, kind=ref.kind, commit=info.commit,
                                         scope=info.subdir or ".", trace_id=ref.trace_id, blocked=blocked),
                   run_dir / "guide")
        if blocked.paths() != decided:  # met only while the guide was read: the label is decided again
            results, all_findings = _add_blocked(em, results, blocked)
            _decide(em, results, incomplete, notes, blocked)
    em.finish("done", "hoàn tất")


def _add_blocked(em: "_Emitter", results: list[ScanResult],
                 blocked: BlockedFiles) -> tuple[list[ScanResult], list[Finding]]:
    """Add a finding, and log it, for every blocked file that has none yet."""
    findings = [f for r in results for f in r.findings]
    known = {f.file for f in findings if f.kind == KIND_BLOCKED_BY_ANTIVIRUS}
    new = [f for f in blocked.findings() if f.file not in known]
    findings += new
    for finding in new:
        em.finding_added(finding, findings)
    return (_with_findings(results, findings) if new else results), findings


def _decide(em: "_Emitter", results: list[ScanResult], incomplete: list[str], notes: list[str],
            blocked: BlockedFiles) -> None:
    verdict = decide(results, incomplete=incomplete)
    # First, so that a long list of other gaps cannot push these lines past the cap.
    not_scanned = [blocked_line(rel) for rel in blocked.paths()] + verdict.not_scanned
    not_scanned += [*NOT_SCANNED_ALWAYS, *notes]
    em.event(
        "verdict.decided",
        {
            "label": verdict.label.value,
            "scanned": _cap(verdict.scanned),
            "not_scanned": _cap(not_scanned),
            "errors": _cap(verdict.errors),
        },
    )


def _run_scanner(scanner, scan_root: Path, timeout: float, em: "_Emitter", blocked: BlockedFiles) -> ScanResult:
    """One scanner. A scanner that fails on a blocked file is recorded as failed; the check goes on."""
    try:
        return scanner.run(scan_root, timeout=timeout, cancelled=em.is_stopped)
    except OSError as exc:
        if not blocked.check(exc):
            raise
        return ScanResult(scanner=scanner.name, status=STATUS_ERROR, error=BLOCKED_SCAN_ERROR,
                          coverage=Coverage(gaps=[Gap("scan", BLOCKED_SCAN_ERROR)]))


def _scan(em: "_Emitter", scanners: list, scan_root: Path, scan_timeout: float, history: History,
          state: SavedState, blocked: BlockedFiles) -> list[ScanResult] | None:
    """The scan step. Returns None when the gate stopped the run. A scanner whose rerun was already used
    before the app closed runs once, with the doubled time."""
    started = time.monotonic()
    em.step_started("scan")
    results: list[ScanResult] = []
    for scanner in scanners:
        em.check_stop()
        used = getattr(scanner, "name", None) in history.scan_replans
        result = _run_scanner(scanner, scan_root, scan_timeout * (2 if used else 1), em, blocked)
        em.check_stop()
        results.append(result)
    # Reruns come after every scanner has run once, so the latest plan.replanned is the rerun in progress.
    _rerun_timed_out(em, scanners, results, scan_root, scan_timeout, history.scan_replans, blocked)
    blocked.sweep(em.check_stop)  # an external scanner that could not read a file does not say why
    # Gate: a scan output that is malformed stops the run here, before anything is logged from it.
    # Nothing after this point reads it.
    problems = scan_problems(results)
    if problems:
        em.step_finished("scan", "failed", started)
        em.finish("failed", "bước scan trả kết quả sai: " + "; ".join(problems))
        return None
    for result in results:
        em.scanner_finished(result)
    all_findings = [f for r in results for f in r.findings]
    # Before any agent reads the checkout: hide the lines with keys, and any scanner text that may quote one.
    exposed = [f for f in all_findings if f.kind == KIND_EXPOSED_SECRET]
    if exposed:
        mask_secrets(scan_root, exposed)
        all_findings = _without_quotes(all_findings, exposed)
        results = _with_findings(results, all_findings)
    if blocked.paths():
        all_findings = blocked.findings() + all_findings  # first: the log keeps only the first findings
        results = _with_findings(results, all_findings)
    state.save_scan(results)
    for finding in all_findings[:FINDINGS_LOGGED_MAX]:
        em.finding_added(finding, all_findings)
    em.step_finished("scan", "done", started)
    return results


def _rerun_timed_out(em: "_Emitter", scanners: list, results: list[ScanResult], scan_root: Path,
                     timeout: float, used: frozenset[str], blocked: BlockedFiles) -> None:
    """Run each scanner that timed out once more, with twice the time. Its new result replaces the old one."""
    for index, scanner in enumerate(scanners):
        change = replan_change("scan", {"status": results[index].status}, fresh_plan_fields())
        if change is None or results[index].scanner in used:
            continue
        em.check_stop()
        em.replanned("scan", change, timeout, timeout * 2, scanner=results[index].scanner)
        results[index] = _run_scanner(scanner, scan_root, timeout * 2, em, blocked)
        em.check_stop()


def scan_problems(results: list[ScanResult]) -> list[str]:
    """The gate after the scan step. Returns one short line per problem; an empty list means the output can be used.

    Checked: every scanner reports a known status, and every finding with a file names a path inside the
    checkout (relative, no '..', no drive letter). A path that fails is not repaired: the run stops."""
    problems: list[str] = []
    for result in results:
        if result.status not in KNOWN_SCAN_STATUSES:
            problems.append(f"{result.scanner}: trạng thái không hợp lệ")
        for finding in result.findings:
            if finding.file is not None and not _inside_checkout(finding.file):
                problems.append(f"{result.scanner}: đường dẫn phát hiện nằm ngoài repo")
                break
    return problems[:GATE_PROBLEMS_MAX]


def _inside_checkout(rel: str) -> bool:
    posix = rel.replace("\\", "/")
    path = PurePosixPath(posix)
    if not posix or path.is_absolute() or ".." in path.parts or DRIVE_PREFIX.match(posix):
        return False
    return True


def _hand_off(em: "_Emitter", incomplete: list[str], reason: str) -> None:
    """The agent did not finish: the reason goes to the label's incomplete list and to a handoff event for a person."""
    incomplete.append(reason)
    em.handoff(reason)


def _investigate(
    em: "_Emitter", investigator: Investigator, chosen: Route, source: Path, agent_dir: Path, budget: Budget,
    history: History, state: SavedState, blocked: BlockedFiles,
) -> tuple[Dispatch, dict[int, str]]:
    """Run the workers of the route in parallel and log each one. The second value holds, per worker that
    could not run at all (no claude CLI, no usable agent file), why."""
    cap = 1 if chosen.kind == ROUTE_FALLBACK else MAX_WORKERS
    planned = chosen.warnings[:cap]
    em.event("route.decided", {
        "route": chosen.kind, "locations": chosen.locations_total, "workers": len(planned), "cap": cap,
        "not_investigated": len(chosen.warnings) - len(planned), "reason": _short(chosen.reason),
    })
    not_run: dict[int, str] = {}
    durations: dict[int, int] = {}
    saved = {i: o for i, o in state.outcomes().items() if 1 <= i <= len(planned)}
    known = {i: known_run(i, planned[i - 1], outcome) for i, outcome in saved.items()}
    not_run.update({i: o["not_run"] for i, o in saved.items() if "not_run" in o})

    def attempt(warning: Warning, index: int, limits: Limits, rerun: bool) -> Investigation:
        observer = Observer(em, f"agent:investigator:{index}", gate=_CALL_SLOTS, budget=budget, limits=limits)
        observer.blocked = blocked
        observer.resume = state.snapshot(index, rerun)
        observer.checkpoint = lambda snapshot: state.save_snapshot(index, rerun, snapshot)
        trace = f"worker-{index}-retry-trace.jsonl" if rerun else f"worker-{index}-trace.jsonl"
        inv = investigator(warning, source, agent_dir / trace, observer)
        if inv is None:
            not_run[index] = "không chạy, chưa cài claude CLI"
            raise RuntimeError("no claude CLI")
        return inv

    def doubled(key: str) -> Limits:
        return replace(INVESTIGATION_LIMITS, **{key: getattr(INVESTIGATION_LIMITS, key) * 2})

    def investigate_one(warning: Warning, index: int) -> Investigation:
        used = history.worker_replans.get(index)
        if used is not None:  # the one rerun was started before the app closed: continue it, no other
            return attempt(warning, index, doubled(used), True)
        inv = attempt(warning, index, INVESTIGATION_LIMITS, False)
        change = replan_change("investigate", {"status": inv.status, "stop_reason": inv.stop_reason.value},
                               fresh_plan_fields())
        if change is None or budget.exhausted():  # no room in the shared budget: nothing to rerun with
            return inv
        em.check_stop()
        key = change["adjust"]
        old = getattr(INVESTIGATION_LIMITS, key)
        em.replanned("investigate", change, old, old * 2, worker=index)
        # From the first turn, not from a snapshot: the snapshot already holds the spent counters.
        return attempt(warning, index, doubled(key), True)

    def run_worker(warning: Warning, index: int) -> Investigation:
        started = time.monotonic()
        try:
            inv = investigate_one(warning, index)
            state.save_outcome(index, investigation_outcome(inv))
            return inv
        except AgentPromptError as exc:
            not_run[index] = f"không chạy, {_short(str(exc))}"
            raise
        finally:
            durations[index] = _ms(started)

    def log(event: dict[str, Any]) -> None:
        kind, index = event["event"], event.get("worker")
        if kind == "worker.started":
            warning = planned[index - 1]
            em.event("worker.started", {
                "worker": index,
                "file": _short(warning.file) if warning.file else None,
                "line": warning.line if warning.line and warning.line >= 1 else None,
                "severity": warning.severity if warning.severity in SEVERITIES else "UNKNOWN",
            })
        elif kind in ("worker.finished", "worker.skipped"):
            status = "skipped" if kind == "worker.skipped" else "not_run" if index in not_run else event["status"]
            stop_reason = event.get("stop_reason")
            turns = event.get("turns", 0)
            if index not in known:  # saved before it is logged; a finished investigation is saved by its worker
                if index in not_run:
                    state.save_outcome(index, {"not_run": not_run[index]})
                elif status == "skipped":
                    state.save_outcome(index, {"skipped": event["reason"]})
                elif status == "error":
                    state.save_outcome(index, {"error": event["error"]})
            em.event("worker.finished", {"worker": index, "status": status, "stop_reason": stop_reason,
                                         "turns": turns, "duration_ms": durations.get(index, 0)})
            if stop_reason:
                em.event("agent.finished", {"agent": "investigator", "stop_reason": stop_reason, "turns": turns},
                         actor=f"agent:investigator:{index}")

    # ConflictError means the run was stopped or finished while a worker was writing: it is not a worker error.
    dispatched = dispatch(chosen, run_worker, log=log, budget=budget, passthrough=(ConflictError,), known=known)
    return dispatched, not_run


def _worker_problem(run: WorkerRun, workers: int) -> str | None:
    """The sentence for a worker that did not finish, or None for a completed one."""
    name = "agent điều tra" if workers == 1 else f"agent điều tra {run.index}"
    if run.skipped is not None:
        return f"{name}: không chạy, hết ngân sách chung của lượt"
    inv = run.investigation
    if inv is None:
        return f"{name}: lỗi {run.error}, kết luận chỉ dựa trên máy quét"
    if inv.status == "completed":
        return None
    if inv.stop_reason.value == "budget_exhausted":
        return f"{name} dừng sớm (budget_exhausted): hết ngân sách chung của lượt, kết luận có thể chưa đủ"
    return f"{name} dừng sớm ({inv.stop_reason.value}), kết luận có thể chưa đủ"


def _summary_items(outcome: Outcome) -> tuple[list[Item], int]:
    """The findings the summary is about: those that change the label and have a file and a line, heaviest
    first, at most SUMMARY_FINDINGS_MAX. The second value is how many are left out."""
    findings = [f for r in outcome.results for f in r.findings]
    by_key = {(f.file, f.line, f.severity): f for f in reversed(findings) if tier_of(f, findings) != "note"}
    items = [replace(item, rule_text=explain_reason(by_key[(item.file, item.line, item.severity)]))
             for item in items_from(outcome) if (item.file, item.line, item.severity) in by_key and item.line >= 1]
    items.sort(key=lambda item: -_SEVERITY_ORDER.get(item.severity, 2))
    return items[:SUMMARY_FINDINGS_MAX], max(len(items) - SUMMARY_FINDINGS_MAX, 0)


def _run_summary(em: "_Emitter", summarizer: Summarizer, outcome: Outcome, budget: Budget) -> None:
    em.check_stop()
    try:
        items, omitted = _summary_items(outcome)
        if not items:
            return
        result = summarizer(outcome, items, Observer(em, "agent:aggregator", gate=_CALL_SLOTS, budget=budget))
        if result is None:
            return
        em.check_stop()
        em.event("summary.published", {
            "claims": [{"file": _short(c.file), "line": c.line,
                        "severity": c.severity if c.severity in SEVERITIES else "UNKNOWN", "text": c.text[:300]}
                       for c in result.published[:SUMMARY_FINDINGS_MAX]],
            "rounds": sum(1 for r in result.rounds if r.get("grade") is not None),
            "from_model": result.published_from["model"],
            "deterministic": result.published_from["deterministic"],
            "omitted": omitted,
        })
    except ConflictError:
        raise
    except Exception:  # the summary is extra: without it the run goes on
        return


def _run_trust(em: "_Emitter", trust: TrustRunner, source_url: str, checkout: Path, cache_dir: Path) -> None:
    em.check_stop()
    started = time.monotonic()
    em.step_started("trust")
    try:
        report = trust(source_url, checkout, cache_dir, em.is_stopped)
        em.check_stop()
        em.event("source.trust", report)
    except ConflictError:
        raise
    except Exception:  # extra information: without it the run goes on
        em.step_finished("trust", "skipped", started)
        return
    em.step_finished("trust", "done", started)


def _run_guide(em: "_Emitter", guide: GuideRunner, inp: GuideInput, guide_dir: Path) -> None:
    started = time.monotonic()
    observer = Observer(em)
    em.step_started("guide")
    result: GuideResult | None = None
    if not inp.blocked.paths():
        try:
            result = guide(inp, guide_dir, observer)
        except ConflictError:
            raise
        except Exception as exc:  # a guide failure is recorded and does not touch the label
            if not (isinstance(exc, OSError) and inp.blocked.check(exc)):
                result = GuideResult(schema_version=1, rules_version=RULES_VERSION, status="failed",
                                     reason=f"lỗi nội bộ: {type(exc).__name__}",
                                     commit=inp.commit, kind=inp.kind, scope=inp.scope)
    if inp.blocked.paths():  # known before the guide, or met while it read
        result = GuideResult(schema_version=1, rules_version=RULES_VERSION, status="skipped",
                             reason="; ".join(blocked_line(rel) for rel in inp.blocked.paths()[:3]),
                             commit=inp.commit, kind=inp.kind, scope=inp.scope,
                             agents=result.agents if result is not None else {})
    record_guide(guide_dir, result)
    for name, row in result.agents.items():
        em.event("agent.finished", {"agent": row["agent"], "stop_reason": row["stop_reason"], "turns": row["turns"]},
                 actor=f"agent:{row['agent']}")
    status = {"done": "done", "skipped": "skipped"}.get(result.status, "failed")
    em.step_finished("guide", status, started)


def _without_quotes(findings: list[Finding], exposed: list[Finding]) -> list[Finding]:
    """A scanner's message can quote the line it found. In a file that holds a key it is dropped."""
    files = {f.file for f in exposed}
    return [
        replace(f, message=f"{f.rule_id} (message hidden: the file holds a possible secret)")
        if f.kind != KIND_EXPOSED_SECRET and f.file is not None and f.file.replace("\\", "/") in files
        else f
        for f in findings
    ]


def _with_findings(results: list[ScanResult], findings: list[Finding]) -> list[ScanResult]:
    """Put the merged findings on the first result. decide() reads findings from all results
    together, so the label does not depend on which result holds them."""
    if not results:
        return results
    head = replace(results[0], findings=list(findings))
    return [head, *(replace(r, findings=[]) for r in results[1:])]


def _record_raised(em: "_Emitter", before: list[Finding], after: list[Finding], agent_findings: list) -> None:
    """Log every existing finding whose severity or tier the agent changed. escalate() keeps the
    position of each existing finding, so the two lists line up by index."""
    for old, new in zip(before, after):
        old_tier = tier_of(old, before)
        new_tier = tier_of(new, after)
        if _sev(old) == _sev(new) and old_tier == new_tier:
            continue
        message = next((a.message for a in agent_findings if a.file == new.file and a.line == new.line), None)
        em.finding_raised(old, new, old_tier, new_tier, _raised_reason(new, after, message))


def _raised_reason(finding: Finding, findings: list[Finding], message: str | None) -> str:
    """The sentence a reader sees for a raised finding: the Vietnamese rule sentence first, then what the agent
    wrote. The agent's message is a second line of meaning; the rule sentence is never replaced by it."""
    sentence = _note_text(finding, findings) or "Agent đánh giá lại mức cảnh báo."
    if not message or not message.strip():
        return sentence
    return _short(f"{sentence} Agent ghi: {message.strip()}")


def _sev(finding: Finding) -> str:
    return finding.severity if finding.severity in SEVERITIES else "UNKNOWN"


def _lfs_notes(pointers: tuple[str, ...]) -> list[str]:
    """Files that are still Git LFS pointers were not downloaded, so they were not scanned."""
    notes = [f"file LFS chưa tải, còn là con trỏ: {p}" for p in pointers[:LFS_NOTE_LIMIT]]
    if len(pointers) > LFS_NOTE_LIMIT:
        notes.append(f"và {len(pointers) - LFS_NOTE_LIMIT} file LFS con trỏ khác chưa tải")
    return notes


class Observer:
    """Writes model.called and tool.finished for an agent, one event per call. The stop check runs before each call."""

    def __init__(self, em: "_Emitter", actor: str = "agent:investigator", *,
                 gate: threading.BoundedSemaphore | None = None, budget: Budget | None = None,
                 limits: Limits = INVESTIGATION_LIMITS) -> None:
        self.em = em
        self.blocked: BlockedFiles | None = None  # the run's record of files the antivirus blocked
        self.limits = limits  # the limits of this investigation; doubled for a rerun
        self.resume: dict[str, Any] | None = None  # a snapshot to continue from
        self.checkpoint: Callable[[dict[str, Any]], None] | None = None  # saves a snapshot after each turn
        self.actor = actor
        self.gate = gate  # limits model calls in flight; None for the guide
        self.budget = budget  # the check's shared budget; the investigation charges it

    @property
    def trace_id(self) -> str:
        """The run's trace_id. The agent traces carry it in their provenance."""
        return self.em.ref.trace_id

    def wrap_model(self, model: Any, actor: str | None = None) -> "_RecordedModel":
        return _RecordedModel(model, self.em, actor or self.actor, self.gate)

    def wrap_tools(self, tools: Any, actor: str | None = None) -> "_RecordedTools":
        return _RecordedTools(tools, self.em, actor or self.actor)


class _RecordedModel:
    def __init__(self, inner: Any, em: "_Emitter", actor: str,
                 gate: threading.BoundedSemaphore | None = None) -> None:
        self._inner = inner
        self._em = em
        self._actor = actor
        self._gate = gate
        self._failed = 0  # failed attempts since the last reply; the next reply is attempt failed+1

    def _call(self, prompt: str, system: str, timeout: float) -> ModelReply:
        if self._gate is None:
            return self._inner.ask(prompt, system, timeout)
        while not self._gate.acquire(timeout=QUEUE_POLL_SECONDS):
            self._em.check_stop()
        try:
            self._em.check_stop()  # the run may have been stopped while this call waited
            return self._inner.ask(prompt, system, timeout)
        finally:
            self._gate.release()

    def ask(self, prompt: str, system: str, timeout: float) -> ModelReply:
        self._em.check_stop()  # a stopped run makes no further model call
        try:
            reply = self._call(prompt, system, timeout)
        except ModelError:
            self._failed += 1
            raise
        cached_read, cached_write = reply.cache_read_tokens, reply.cache_write_tokens
        self._em.event(
            "model.called",
            {
                "model": (reply.models_used[0] if reply.models_used else (getattr(self._inner, "model", None) or "unknown"))[:128],
                "input_tokens": max(reply.input_tokens - cached_read - cached_write, 0),
                "cache_read_tokens": cached_read,
                "cache_write_tokens": cached_write,
                "output_tokens": reply.output_tokens,
                "duration_ms": int(reply.seconds * 1000),
                "attempt": self._failed + 1,
                "cost_usd": reply.cost_usd,
            },
            actor=self._actor,
        )
        self._failed = 0
        return reply

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)


class _RecordedTools:
    def __init__(self, inner: Any, em: "_Emitter", actor: str) -> None:
        self._inner = inner
        self._em = em
        self._actor = actor

    def list_files(self, path: str = ".") -> str:
        return self._run("list_files", f"thư mục {path}", lambda: self._inner.list_files(path))

    def read_file(self, path: str, start_line: int = 1) -> str:
        what = f"đọc {path}" if start_line == 1 else f"đọc {path} từ dòng {start_line}"
        return self._run("read_file", what, lambda: self._inner.read_file(path, start_line))

    def grep(self, text: str, path: str = ".") -> str:
        return self._run("grep", f"tìm \"{text}\" trong {path}", lambda: self._inner.grep(text, path))

    def _run(self, tool: str, summary: str, call) -> str:
        self._em.check_stop()
        started = time.monotonic()
        try:
            out = call()
        except Exception:
            self._emit(tool, summary, "error", started)
            raise
        self._emit(tool, summary, "ok", started)
        return out

    def _emit(self, tool: str, summary: str, status: str, started: float) -> None:
        self._em.event(
            "tool.finished",
            {"tool": tool, "args_summary": _short(summary), "status": status, "duration_ms": _ms(started)},
            actor=self._actor,
        )

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)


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


def _note_text(finding: Finding, findings: list[Finding]) -> str | None:
    """The sentence a reader sees: a note says why it does not change the label, a reason says it does."""
    tier = tier_of(finding, findings)
    if tier == "note":
        return _short(explain_note(finding))
    if tier in ("block", "review"):
        return _short(explain_reason(finding))
    return None


def _ms(started: float) -> int:
    return int((time.monotonic() - started) * 1000)


class _Emitter:
    def __init__(self, store: EventStore, ref: RunRef) -> None:
        self.store = store
        self.ref = ref
        self.mute = False  # True while a step that is already in the log is rebuilt

    @contextmanager
    def muted(self, mute: bool) -> Iterator[None]:
        before, self.mute = self.mute, mute
        try:
            yield
        finally:
            self.mute = before

    def is_stopped(self) -> bool:
        """True once the run has a run.finished, i.e. the user stopped it (or it was finished elsewhere)."""
        return self.store.run_status(self.ref.run_id) != "running"

    def check_stop(self) -> None:
        if self.is_stopped():
            raise _Stopped()

    def event(self, type: str, data: dict, actor: str = "workflow") -> None:
        if self.mute:
            return
        self.store.append(
            run_id=self.ref.run_id,
            type=type,
            actor=actor,
            data=data,
            trace_id=self.ref.trace_id,
            span_id=secrets.token_hex(8),
        )

    def replanned(self, step: str, change: dict[str, Any], old: float, new: float, *,
                  scanner: str | None = None, worker: int | None = None) -> None:
        reason = {"scan_timeout": "timeout", "max_turns": "max_turns", "max_seconds": "time_limit"}[change["adjust"]]
        self.event("plan.replanned", {"step": step, "scanner": scanner, "worker": worker, "reason": reason,
                                      "limit": change["adjust"], "old_limit": old, "new_limit": new})

    def handoff(self, reason: str) -> None:
        self.event("handoff.requested", {"to": "human", "reason": _short(reason)})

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
                "note": _note_text(finding, findings),
            },
            actor=f"scanner:{finding.scanner}" if finding.scanner != "agent" else "agent:investigator",
        )

    def finding_raised(self, old: Finding, new: Finding, old_tier: str, new_tier: str, reason: str) -> None:
        self.event(
            "finding.raised",
            {
                "scanner": old.scanner[:64],
                "rule_id": old.rule_id[:128],
                "file": _short(old.file) if old.file else None,
                "line": old.line if old.line and old.line >= 1 else None,
                "from_severity": _sev(old),
                "to_severity": _sev(new),
                "from_tier": old_tier,
                "to_tier": new_tier,
                "reason": _short(reason),
            },
            actor="agent:investigator",
        )

    def finish(self, status: str, reason: str) -> None:
        self.mute = False  # the end of a run is always written, also when a rebuilt step failed
        self.event("run.finished", {"status": status, "reason": _short(reason)})
