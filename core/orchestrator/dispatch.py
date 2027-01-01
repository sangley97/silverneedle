"""The dispatcher: send up to MAX_WORKERS investigation workers, then merge what they raised.

A worker is one run of core.harness.loop.investigate() on one warning. Workers do not see each
other's results and do not talk to each other. The dispatcher runs them in parallel, then merges
their reports in the order the warnings were planned, so the result does not depend on which
worker finishes first.

Rules that hold for every merge:
- Only completed workers are merged. A worker that stopped early contributes nothing, and the
  label stays at least INSUFFICIENT (core.verdict.decide with incomplete=...), as for one agent.
- A worker can only raise a severity or add a concern. core.harness.escalation.escalate() does
  the merge, one worker at a time, so a later worker cannot lower what an earlier one raised.

The cap is MAX_WORKERS. It is a constant in code, not a setting: a route with more locations
sends the strongest MAX_WORKERS and records the rest as not investigated. Budgets and retries
are not here; they belong to a later step.
"""

from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field, replace
from typing import Any

from core.harness.budget import Budget
from core.harness.escalation import escalate
from core.harness.loop import Investigation, Warning
from core.orchestrator.route import FALLBACK_WORKERS, ROUTE_FALLBACK, ROUTE_NONE, Route, route
from core.scanners.base import STATUS_OK, Finding, ScanResult

MAX_WORKERS = 3

WorkerRunner = Callable[[Warning, int], Investigation]
LogSink = Callable[[dict[str, Any]], None]
FileExists = Callable[[str], bool]


@dataclass
class WorkerRun:
    index: int  # 1-based, in plan order
    warning: Warning
    investigation: Investigation | None = None
    error: str | None = None  # exception type name when the worker raised; no message, no paths
    skipped: str | None = None  # reason no worker ran (the budget was spent before it could start)


@dataclass
class Dispatch:
    route: Route
    sent: list[WorkerRun] = field(default_factory=list)
    not_investigated: list[Warning] = field(default_factory=list)  # over the cap, never sent
    cap: int = MAX_WORKERS  # MAX_WORKERS, or FALLBACK_WORKERS on the fallback branch


@dataclass
class Merged:
    findings: list[Finding]
    applied: list[str] = field(default_factory=list)
    dropped: list[str] = field(default_factory=list)
    incomplete: list[str] = field(default_factory=list)  # reasons for decide(incomplete=...)


@dataclass
class Outcome:
    route: Route
    dispatch: Dispatch
    merged: Merged
    results: list[ScanResult]  # the scan results, with the merged findings on the first one
    status: str = "completed"  # "budget_exhausted" when the shared Budget stopped any worker or skipped one


def dispatch(route_: Route, run_worker: WorkerRunner, *, log: LogSink | None = None,
             budget: Budget | None = None, passthrough: tuple[type[Exception], ...] = (),
             known: dict[int, WorkerRun] | None = None) -> Dispatch:
    """Run the workers of a route. An exception of a worker becomes that worker's error, except the
    types in passthrough, which end the whole dispatch (the caller's "this run was stopped").

    known holds workers that already ended before this dispatch (a run that is continued). They are reported
    as they ended: no model call, and the budget does not skip them."""
    cap = FALLBACK_WORKERS if route_.kind == ROUTE_FALLBACK else MAX_WORKERS
    planned = route_.warnings[:cap]
    result = Dispatch(route=route_, not_investigated=list(route_.warnings[cap:]), cap=cap)
    if route_.kind == ROUTE_NONE:
        return result
    known = known or {}
    runs = [known.get(i) or WorkerRun(index=i, warning=w) for i, w in enumerate(planned, start=1)]
    _emit(log, {
        "event": "route.decided",
        "route": route_.kind,
        "locations": route_.locations_total,
        "workers": len(runs),
        "cap": cap,
        "not_investigated": len(result.not_investigated),
        "reason": route_.reason,
    })
    futures = {}
    with ThreadPoolExecutor(max_workers=len(runs)) as pool:
        for run in runs:
            if run.index in known:
                if run.skipped is not None:
                    _emit(log, {"event": "worker.skipped", "worker": run.index, "reason": run.skipped})
                else:
                    _emit(log, {"event": "worker.started", "worker": run.index, "warning": run.warning.describe()})
                    _emit(log, _finished_event(run))
                continue
            spent = budget.exhausted() if budget is not None else None
            if spent:
                run.skipped = spent
                _emit(log, {"event": "worker.skipped", "worker": run.index, "reason": spent})
                continue
            _emit(log, {"event": "worker.started", "worker": run.index, "warning": run.warning.describe()})
            futures[pool.submit(run_worker, run.warning, run.index)] = run
        for future in as_completed(futures):
            run = futures[future]
            try:
                run.investigation = future.result()
            except passthrough:
                raise
            except Exception as exc:  # one worker failing must not hide the others
                run.error = type(exc).__name__
            _emit(log, _finished_event(run))
    result.sent = runs
    return result


def merge(findings: list[Finding], dispatched: Dispatch, file_exists: FileExists,
          *, log: LogSink | None = None) -> Merged:
    current = list(findings)
    merged = Merged(findings=current)
    for run in dispatched.sent:
        inv = run.investigation
        if run.skipped is not None:
            merged.incomplete.append(f"worker {run.index} không chạy: {run.skipped}")
            continue
        if inv is None:
            merged.incomplete.append(f"worker {run.index} lỗi {run.error}, kết luận chỉ dựa trên máy quét")
            continue
        if inv.status != "completed":
            merged.incomplete.append(f"worker {run.index} dừng sớm ({inv.stop_reason.value})")
            continue
        esc = escalate(current, inv.agent_findings, file_exists)
        current = esc.findings
        merged.applied.extend(esc.applied)
        merged.dropped.extend(esc.dropped)
    merged.findings = current
    _emit(log, {
        "event": "dispatch.merged",
        "findings": len(current),
        "applied": len(merged.applied),
        "dropped": len(merged.dropped),
        "incomplete": len(merged.incomplete),
        "not_investigated": len(dispatched.not_investigated),
        "skipped": sum(1 for run in dispatched.sent if run.skipped is not None),
    })
    return merged


def check(results: list[ScanResult], run_worker: WorkerRunner, file_exists: FileExists,
          *, log: LogSink | None = None, budget: Budget | None = None) -> Outcome:
    """Route the scan findings, dispatch the workers, merge, and return the findings for decide().

    With a budget, the status says whether it ran out: the findings still hold every completed
    report and every scanner finding, so the caller gets the best result there is, with the status."""
    all_findings = [f for r in results for f in r.findings]
    # The router falls back to one worker when a scanner did not finish: the locations may be incomplete.
    chosen = route(all_findings, scan_complete=all(r.status == STATUS_OK for r in results))
    sent = dispatch(chosen, run_worker, log=log, budget=budget)
    merged = merge(all_findings, sent, file_exists, log=log)
    stopped = any(r.skipped is not None or (r.investigation is not None and
                                            r.investigation.stop_reason.value == "budget_exhausted")
                  for r in sent.sent)
    return Outcome(route=chosen, dispatch=sent, merged=merged, results=with_findings(results, merged.findings),
                   status="budget_exhausted" if stopped else "completed")


def with_findings(results: list[ScanResult], findings: list[Finding]) -> list[ScanResult]:
    """Put the findings on the first result. decide() reads findings from all results together,
    so the label does not depend on which result holds them."""
    if not results:
        return results
    head = replace(results[0], findings=list(findings))
    return [head, *(replace(r, findings=[]) for r in results[1:])]


def _finished_event(run: WorkerRun) -> dict[str, Any]:
    inv = run.investigation
    event: dict[str, Any] = {"event": "worker.finished", "worker": run.index, "warning": run.warning.describe()}
    if inv is None:
        event.update({"status": "error", "error": run.error})
        return event
    event.update({
        "status": inv.status,
        "stop_reason": inv.stop_reason.value,
        "turns": inv.turns,
        "input_tokens": inv.input_tokens,
        "output_tokens": inv.output_tokens,
        "seconds": round(inv.seconds, 2),
        "agent_findings": len(inv.agent_findings),
    })
    return event


def _emit(log: LogSink | None, event: dict[str, Any]) -> None:
    if log is not None:
        log(event)
