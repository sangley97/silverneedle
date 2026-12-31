"""Command line: scan a target, follow its strongest warning once, and print the result.

    python -m core.harness.run --target <dir> [--run-dir <dir>] [--trace-out <file>]
                               [--max-turns N] [--max-seconds S]

The check runs as three steps: scan, investigate, verdict. With --run-dir, the plan, the state
of each step, and an agent checkpoint after every turn are written to that folder (see
core/harness/runstore.py). If the process stops, run the same command again with the same
--run-dir: finished steps are read back from the folder, and the agent continues from its last
checkpoint. A folder made for a different target, agent file, model, or scanner is refused.
Without --run-dir the check still runs, but nothing is kept for a later resume.

Each step has a done_when rule in plan.json. A step whose output fails its rule is marked failed. The
plan then gets one replan for that step when the failure has a known alternative: a scan that timed
out runs again with a longer timeout, and an investigation that hit its turn or time limit runs again
from its first turn with a larger limit. Each replan is a new plan revision and a plan.replanned line
in the run log; a step is replanned at most once.

The scanner runs first and gives the warning to follow. The investigation can only raise
severities. The label is decided again afterwards with core.verdict.decide().
Run it from a directory outside any git repository if you use the claude CLI.
"""

from __future__ import annotations

import argparse
import json
import secrets
import sys
import tempfile
import time
from dataclasses import asdict, replace
from pathlib import Path
from typing import Any

from core.harness.actions import AgentFinding
from core.harness.agent import AgentPrompt, AgentPromptError, load_agent_prompt
from core.harness.claude_cli import DEFAULT_MODEL, ClaudeCli
from core.harness.escalation import escalate
from core.harness.loop import Investigation, Limits, Mode, ModelCaller, Warning, investigate
from core.harness.runstore import (
    AGENT_OUTPUT,
    DONE_WHEN,
    PLAN_FILE,
    REPORT_OUTPUT,
    SCAN_OUTPUT,
    SETTLED_STATUSES,
    STATE_SCHEMA_VERSION,
    write_json_atomic,
    STEP_NAMES,
    RunDir,
    RunMismatch,
    apply_replan,
    check_done_when,
    check_plan,
    fresh_plan_fields,
    fresh_state,
    replan_change,
    scan_from_dict,
    scan_to_dict,
    stable_hash,
    target_digest,
)
from core.harness.tools import ReadOnlyTools
from core.scanners.base import (
    KIND_EXPOSED_SECRET,
    KIND_MALICIOUS_PACKAGE,
    KIND_SCANNER_IGNORE,
    KIND_VULNERABLE_DEPENDENCY,
    Finding,
    ScanResult,
)
from core.scanners.skillspector import SkillSpectorScanner
from core.verdict import decide
from core.verdict.downgrade import Approval, gate_label

_SEVERITY_ORDER = {"CRITICAL": 4, "HIGH": 3, "MEDIUM": 2, "UNKNOWN": 2, "LOW": 1}


# Kinds the agent cannot check by reading the repository: it would spend turns, or stop early and raise the label.
NOT_INVESTIGATED_KINDS = frozenset(
    {KIND_SCANNER_IGNORE, KIND_EXPOSED_SECRET, KIND_VULNERABLE_DEPENDENCY, KIND_MALICIOUS_PACKAGE}
)


def pick_warning(findings: list[Finding]) -> Warning | None:
    findings = [f for f in findings if f.kind not in NOT_INVESTIGATED_KINDS]
    if not findings:
        return None
    top = max(findings, key=lambda f: _SEVERITY_ORDER.get(f.severity, 2))
    return Warning(file=top.file, line=top.line, severity=top.severity, kind=top.kind, message=top.message)


class RunLog:
    """Appends step, checkpoint and verdict events to the run folder's log, one JSON line each."""

    def __init__(self, run_dir: RunDir) -> None:
        self.run_dir = run_dir
        self.seq = 0
        if run_dir.log_path.is_file():
            with run_dir.log_path.open(encoding="utf-8") as fh:
                self.seq = sum(1 for _ in fh)

    def emit(self, event_type: str, data: dict[str, Any]) -> None:
        self.run_dir.append_log(self.seq, event_type, data)
        self.seq += 1


def _run_step(
    name: str,
    input_hash: str,
    output: str,
    state: dict[str, Any],
    run_dir: RunDir,
    log: RunLog,
    work,
    rule: dict[str, Any] | None = None,
) -> Any:
    """Run one step, or read back its saved output if it is already settled with the same input.

    With a done_when rule, the output is checked after the step runs. A failed rule leaves the step
    with status "failed" and the reason in state; the caller decides whether the plan has a replan.
    """
    step = state["steps"][name]
    if step["status"] in SETTLED_STATUSES and step["input_hash"] == input_hash:
        log.emit("step.finished", {"step": name, "status": "skipped", "duration_ms": 0})
        return run_dir.read_output(output)
    state["steps"][name] = {"status": "running", "input_hash": input_hash, "output": output, "done_when": None}
    run_dir.save_state(state)
    log.emit("step.started", {"step": name})
    started = time.monotonic()
    result = work()
    run_dir.write_output(output, result)
    reason = None if rule is None else check_done_when(rule, result)
    status = "failed" if reason else "done"
    state["steps"][name] = {"status": status, "input_hash": input_hash, "output": output, "done_when": reason}
    run_dir.save_state(state)
    data: dict[str, Any] = {
        "step": name, "status": status, "duration_ms": int((time.monotonic() - started) * 1000),
    }
    if rule is not None:
        data["done_when"] = "met" if reason is None else f"not met: {reason}"[:200]
    log.emit("step.finished", data)
    return result


def _agent_result(inv: Investigation) -> dict[str, Any]:
    return {
        "status": inv.status,
        "stop_reason": inv.stop_reason.value,
        "detail": inv.detail,
        "turns": inv.turns,
        "retries": inv.retries,
        "models_seen": inv.models_seen,
        "input_tokens": inv.input_tokens,
        "output_tokens": inv.output_tokens,
        "cost_usd": inv.cost_usd,
        "seconds": round(inv.seconds, 2),
        "summary": inv.summary,
        "agent_findings": [asdict(f) for f in inv.agent_findings],
        "partial_observations": inv.observations if inv.status != "completed" else [],
    }


def run_check(
    target: Path,
    *,
    scanner,
    model: ModelCaller,
    model_name: str,
    limits: Limits,
    agent: AgentPrompt,
    run_dir: RunDir,
    scan_timeout: float = 300.0,
    trace_path: Path | None = None,
    provenance: dict[str, Any] | None = None,
    clock=time.monotonic,
    sleep=time.sleep,
    run_id: str | None = None,
    trace_id: str | None = None,
    approval: Approval | None = None,
) -> dict[str, Any]:
    """Run or resume the three steps and return the report. Raises RunMismatch for a foreign folder."""
    digest = target_digest(target)
    expected = {
        "target_digest": digest,
        "agent_sha256": agent.sha256,
        "model": model_name,
        "scanner": scanner.name,
    }
    if run_dir.exists():
        plan = run_dir.load_plan()
        check_plan(plan, expected)
        state = run_dir.load_state()
        resumed = True
    else:
        run_id = run_id or secrets.token_hex(8)
        trace_id = trace_id or secrets.token_hex(16)
        plan = {
            "schema_version": STATE_SCHEMA_VERSION,
            "run_id": run_id,
            "trace_id": trace_id,
            "steps": [{"name": name, "done_when": DONE_WHEN[name]} for name in STEP_NAMES],
            "agent_file": agent.file,
            "agent_name": agent.name,
            "limits": asdict(limits),  # the limits of the first start; a resume uses the limits it is given
            "scanner_version": None,  # filled in after the scan step
            **expected,
            **fresh_plan_fields(),
            "created_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        }
        state = fresh_state(run_id, trace_id)
        run_dir.create(plan, state)
        resumed = False
    missing = [key for key in fresh_plan_fields() if key not in plan]
    for key in missing:  # a folder made before replans existed gets the same defaults as a new one
        plan[key] = fresh_plan_fields()[key]
    if missing:
        write_json_atomic(run_dir.plan_path, plan)

    log = RunLog(run_dir)
    if not resumed:
        log.emit("run.created", {"source_url": f"local:{digest[:12]}", "commit": None, "kind": "skill"})
    if state["status"] == "done":
        return run_dir.read_output(REPORT_OUTPUT)
    if resumed:
        first_open = next((n for n in STEP_NAMES if state["steps"][n]["status"] not in SETTLED_STATUSES), None)
        snap = state.get("agent")
        log.emit("run.resumed", {
            "from_step": first_open or "verdict",
            "from_turn": snap["turns"] if snap else None,
        })

    provenance = provenance or {}
    tools = ReadOnlyTools(target)

    def attempts(step: str) -> int:
        return sum(1 for r in plan["replans"] if r["step"] == step)

    def effective_scan_timeout() -> float:
        return scan_timeout * plan["adjust"]["scan_timeout"]

    def effective_limits() -> Limits:
        return replace(
            limits,
            max_turns=max(1, int(limits.max_turns * plan["adjust"]["max_turns"])),
            max_seconds=limits.max_seconds * plan["adjust"]["max_seconds"],
        )

    def run_planned(name: str, input_hash, output: str, work, rule) -> Any:
        """Run a step; if it fails and the plan has an alternative, apply the replan and run it again."""
        while True:
            result = _run_step(name, input_hash(), output, state, run_dir, log, work, rule)
            if state["steps"][name]["status"] != "failed":
                return result
            change = replan_change(name, result, plan)
            if change is None:
                return result
            old_revision = plan["revision"]
            apply_replan(plan, name, change)
            if change["fresh"]:
                state["agent"] = None
                run_dir.retire_turns(f"revision-{old_revision:03d}")
            run_dir.save_state(state)
            write_json_atomic(run_dir.plan_path, plan)
            log.emit("plan.replanned", {
                "step": name, "revision": plan["revision"], "reason": change["reason"],
                "adjust": change["adjust"], "factor": plan["adjust"][change["adjust"]],
            })

    # Step 1: scan. The scanner only reads text; it never runs code from the target.
    def do_scan() -> dict[str, Any]:
        scan = scanner.run(target, timeout=effective_scan_timeout())
        log.emit("scanner.finished", {
            "scanner": scanner.name,
            "version": (scan.version or "unknown")[:64],
            "status": scan.status if scan.status in ("ok", "error", "timeout") else "error",
            "duration_ms": int(scan.duration_seconds * 1000),
            "scanned_count": len(scan.coverage.scanned),
            "gaps": [f"{g.item}: {g.reason}"[:200] for g in scan.coverage.gaps][:200],
        })
        return scan_to_dict(scan)

    scan_dict = run_planned(
        "scan",
        lambda: stable_hash({"target_digest": digest, "scanner": scanner.name, "attempt": attempts("scan")}),
        SCAN_OUTPUT, do_scan, DONE_WHEN["scan"],
    )
    if plan.get("scanner_version") != scan_dict.get("version"):
        plan["scanner_version"] = scan_dict.get("version")
        write_json_atomic(run_dir.plan_path, plan)
    scan = scan_from_dict(scan_dict)
    before = decide([scan])
    warning = pick_warning(scan.findings)

    # Step 2: investigate. Skipped when the scan has no warning to follow.
    def on_checkpoint(snap: dict[str, Any]) -> None:
        state["agent"] = snap
        run_dir.save_state(state)
        last = snap["trace"][-1] if snap["trace"] else None
        rel = run_dir.write_turn(snap["turns"], {"turn": snap["turns"], "trace_row": last})
        log.emit("checkpoint.saved", {"step": "investigate", "turn": snap["turns"], "path": rel})

    def do_investigate() -> dict[str, Any]:
        if warning is None:
            return {"status": "not_run", "stop_reason": None}
        inv = investigate(
            warning, tools, model, effective_limits(), mode=Mode.EXECUTE,
            clock=clock, sleep=sleep, trace_path=trace_path, provenance=provenance, agent=agent,
            resume=state.get("agent"), checkpoint=on_checkpoint,
        )
        return _agent_result(inv)

    agent_result = run_planned(
        "investigate",
        lambda: stable_hash({
            "scan": scan_dict,
            "agent_sha256": agent.sha256,
            "model": model_name,
            "warning": warning.describe() if warning else None,
            "attempt": attempts("investigate"),
        }),
        AGENT_OUTPUT, do_investigate, DONE_WHEN["investigate"],
    )

    # Step 3: verdict. Escalation only raises severities, and the label is decided again here.
    def do_verdict() -> dict[str, Any]:
        completed = agent_result.get("status") == "completed"
        after_findings = list(scan.findings)
        applied: list[str] = []
        dropped: list[str] = []
        if completed:
            findings = [AgentFinding(**f) for f in agent_result["agent_findings"]]
            merged = escalate(scan.findings, findings, _file_exists(tools))
            after_findings = merged.findings
            applied, dropped = merged.applied, merged.dropped
        incomplete = []
        if agent_result.get("status") not in ("completed", "not_run"):
            incomplete = [f"agent điều tra dừng sớm ({agent_result['stop_reason']})"]
        after = decide([_with_findings(scan, after_findings)], incomplete=incomplete)
        label, gate_note = gate_label(before.label, after.label, approval)
        if approval is not None and gate_note and label is after.label:
            log.emit("approval.resolved", {"reviewer": approval.reviewer.strip()[:64], "decision": "lowered"})
        log.emit("verdict.decided", {
            "label": label.value,
            "scanned": [s[:200] for s in after.scanned][:200],
            "not_scanned": [s[:200] for s in after.not_scanned][:200],
            "errors": [s[:200] for s in after.errors][:200],
        })
        return {
            "before": before.label.value,
            "after": label.value,
            "gate": gate_note,
            "warning": warning.describe() if warning else None,
            "investigation": None if warning is None else {
                **agent_result,
                "provenance": provenance,
                "applied": applied,
                "dropped": dropped,
            },
        }

    report = run_planned(
        "verdict", lambda: stable_hash({"scan": scan_dict, "agent": agent_result}),
        REPORT_OUTPUT, do_verdict, DONE_WHEN["verdict"],
    )
    state["status"] = "done"
    run_dir.save_state(state)
    failed = [n for n in STEP_NAMES if state["steps"][n]["status"] == "failed"]
    reason = "all steps done" if not failed else f"steps failed after replans: {', '.join(failed)}"
    log.emit("run.finished", {"status": "done", "reason": reason})
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--target", required=True, type=Path)
    parser.add_argument("--run-dir", type=Path, default=None,
                        help="folder for the plan, step state and checkpoints; rerun with it to continue")
    parser.add_argument("--model", default=DEFAULT_MODEL, help="pinned model; default %(default)s")
    parser.add_argument("--max-turns", type=int, default=20)
    parser.add_argument("--max-seconds", type=float, default=600.0)
    parser.add_argument("--max-budget-usd", type=float, default=None)
    parser.add_argument("--trace-out", type=Path, default=None)
    parser.add_argument("--scan-timeout", type=float, default=300.0)
    parser.add_argument("--approval-reviewer", default=None, help="name of the person who approves a lower label")
    parser.add_argument("--approval-reason", default=None, help="why the label may go lower")
    args = parser.parse_args(argv)

    try:
        agent = load_agent_prompt()
    except AgentPromptError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    if args.run_dir is not None:
        run_dir = RunDir(args.run_dir)
        if not run_dir.exists() and args.run_dir.exists() and any(args.run_dir.iterdir()):
            print(f"error: {PLAN_FILE} not found in a non-empty folder; choose an empty --run-dir",
                  file=sys.stderr)
            return 2
        return _execute(args, agent, run_dir, args.trace_out)

    with tempfile.TemporaryDirectory(prefix="silverneedle-run-") as tmp:
        return _execute(args, agent, RunDir(Path(tmp)), args.trace_out)


def _execute(args: argparse.Namespace, agent: AgentPrompt, run_dir: RunDir, trace_out: Path | None) -> int:
    limits = Limits(max_turns=args.max_turns, max_seconds=args.max_seconds)
    model = ClaudeCli(model=args.model, max_budget_usd=args.max_budget_usd)
    trace = trace_out if trace_out is not None else (run_dir.path / "trace.jsonl" if args.run_dir else None)
    try:
        out = run_check(
            args.target,
            scanner=SkillSpectorScanner(),
            model=model,
            model_name=args.model,
            limits=limits,
            agent=agent,
            run_dir=run_dir,
            scan_timeout=args.scan_timeout,
            trace_path=trace,
            provenance=model.provenance(),
            approval=Approval(args.approval_reviewer, args.approval_reason)
            if args.approval_reviewer and args.approval_reason else None,
        )
    except RunMismatch as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    if out.get("investigation") is None and out.get("warning") is None:
        # No warning to follow: same output as before the run folder existed.
        out = {"before": out["before"], "investigation": None}
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


def _file_exists(tools: ReadOnlyTools):
    def check(rel: str) -> bool:
        try:
            return tools.resolve(rel).is_file()
        except Exception:  # any refusal means the file is not usable
            return False

    return check


def _with_findings(scan: ScanResult, findings: list[Finding]) -> ScanResult:
    return replace(scan, findings=findings)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
