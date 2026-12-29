"""Command line: scan a target, route its warnings, run up to MAX_WORKERS workers, merge, and print the result.

    python -m core.orchestrator.run --target <dir> [--log <file.jsonl>] [--trace-dir <dir>]
                                    [--model M] [--max-turns N] [--max-seconds S]

--log writes one JSON line per event: route.decided, worker.started, worker.finished,
dispatch.merged. --trace-dir writes one agent trace per worker (worker-<n>-trace.jsonl).
Run it from a directory outside any git repository if you use the claude CLI.
The label is decided by core.verdict.decide() from the scan findings and the merged reports.
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict
from pathlib import Path
from typing import Any

from core.harness.agent import AgentPromptError, load_agent_prompt
from core.harness.budget import Budget
from core.harness.claude_cli import DEFAULT_MODEL, ClaudeCli
from core.harness.loop import Limits, Mode, Warning, investigate
from core.harness.tools import ReadOnlyTools
from core.orchestrator.dispatch import MAX_WORKERS, Outcome, check
from core.orchestrator.aggregate import aggregate
from core.orchestrator.faults import FaultDraft, FaultModel, FaultScanner, FaultTools
from core.scanners.base import ScanResult
from core.verdict import decide
from core.workflow.check import default_scanners


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--target", required=True, type=Path)
    parser.add_argument("--log", type=Path, default=None, help="JSON lines of the dispatch events")
    parser.add_argument("--trace-dir", type=Path, default=None, help="one agent trace per worker")
    parser.add_argument("--model", default=DEFAULT_MODEL, help="pinned model; default %(default)s")
    parser.add_argument("--max-turns", type=int, default=20)
    parser.add_argument("--max-seconds", type=float, default=600.0)
    parser.add_argument("--scan-timeout", type=float, default=300.0)
    parser.add_argument("--max-turns-total", type=int, default=None, help="model replies across all workers")
    parser.add_argument("--max-tokens-total", type=int, default=None, help="input plus output tokens, all workers")
    parser.add_argument("--max-usd-total", type=float, default=None, help="cost across all workers, if the CLI reports it")
    parser.add_argument("--inject-model-faults", type=int, default=0,
                        help="deliberate: each worker's first N model calls fail transiently")
    parser.add_argument("--inject-tool-faults", type=int, default=0,
                        help="deliberate: each worker's first N tool calls fail with a transient read error")
    parser.add_argument("--inject-scanner-fault", choices=["none", "timeout", "error"], default="none",
                        help="deliberate: the SkillSpector step returns this status")
    parser.add_argument("--aggregate", action="store_true",
                        help="write a summary of the workers' results, graded in code and revised at most 3 times")
    parser.add_argument("--inject-draft-fault", action="store_true",
                        help="deliberate: the first summary draft names a line that is not a finding")
    args = parser.parse_args(argv)

    try:
        agent = load_agent_prompt()
    except AgentPromptError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    target: Path = args.target.resolve()
    log_file = _open_log(args.log)

    def log(event: dict[str, Any]) -> None:
        if log_file is not None:
            log_file.write(json.dumps(event, ensure_ascii=False) + "\n")
            log_file.flush()

    scanners = default_scanners()
    if args.inject_scanner_fault != "none":
        scanners = [FaultScanner(args.inject_scanner_fault, log) if sc.name == "skillspector" else sc
                    for sc in scanners]
    results: list[ScanResult] = [sc.run(target, timeout=args.scan_timeout) for sc in scanners]
    all_findings = [f for r in results for f in r.findings]
    before = decide(results)
    limits = Limits(max_turns=args.max_turns, max_seconds=args.max_seconds)
    tools = ReadOnlyTools(target)
    budget = Budget(max_turns=args.max_turns_total, max_tokens=args.max_tokens_total, max_usd=args.max_usd_total)

    def run_worker(warning: Warning, index: int):
        cli = ClaudeCli(model=args.model)
        model = FaultModel(cli, args.inject_model_faults, index, log) if args.inject_model_faults else cli
        worker_tools = ReadOnlyTools(target)
        if args.inject_tool_faults:
            worker_tools = FaultTools(worker_tools, args.inject_tool_faults, index, log)
        trace = None
        if args.trace_dir is not None:
            args.trace_dir.mkdir(parents=True, exist_ok=True)
            trace = args.trace_dir / f"worker-{index}-trace.jsonl"
        provenance = {**cli.provenance(), "orchestrator": {"worker": index, "cap": MAX_WORKERS}}
        return investigate(warning, worker_tools, model, limits, mode=Mode.EXECUTE, trace_path=trace,
                           provenance=provenance, agent=agent, budget=budget)

    try:
        outcome = check(results, run_worker, _file_exists(tools), log=log, budget=budget)
        log({"event": "budget.final", **budget.snapshot(), "budget_status": outcome.status})
        aggregated = None
        if args.aggregate:
            draft_model = ClaudeCli(model=args.model)
            if args.inject_draft_fault:
                draft_model = FaultDraft(draft_model, log)
            aggregated = aggregate(outcome, draft_model, budget=budget, log=log)
    finally:
        if log_file is not None:
            log_file.close()

    after = decide(outcome.results, incomplete=outcome.merged.incomplete)
    report = _report(outcome, before.label.name, after.label.name, len(all_findings), budget)
    if aggregated is not None:
        report["aggregate"] = _aggregate_block(aggregated)
    print(json.dumps(report,
                     ensure_ascii=False, indent=2))
    return 0


def _report(outcome: Outcome, before: str, after: str, findings_total: int, budget: Budget) -> dict[str, Any]:
    return {
        "before": before,
        "after": after,
        "budget_status": outcome.status,
        "budget": budget.snapshot(),
        "route": outcome.route.kind,
        "locations": outcome.route.locations_total,
        "findings_scanned": findings_total,
        "cap": outcome.dispatch.cap,
        "workers": [
            {
                "worker": run.index,
                "warning": run.warning.describe(),
                "status": None if run.investigation is None else run.investigation.status,
                "stop_reason": None if run.investigation is None else run.investigation.stop_reason.value,
                "error": run.error,
                "turns": None if run.investigation is None else run.investigation.turns,
                "input_tokens": None if run.investigation is None else run.investigation.input_tokens,
                "output_tokens": None if run.investigation is None else run.investigation.output_tokens,
                "agent_findings": [] if run.investigation is None else [asdict(f) for f in run.investigation.agent_findings],
                "skipped": run.skipped,
            }
            for run in outcome.dispatch.sent
        ],
        # Every warning that no worker looked at, and why: over the cap, or the budget was spent first.
        "not_investigated": [
            *({"warning": w.describe(), "reason": f"over the cap of {outcome.dispatch.cap} workers"}
              for w in outcome.dispatch.not_investigated),
            *({"warning": run.warning.describe(), "reason": run.skipped}
              for run in outcome.dispatch.sent if run.skipped is not None),
        ],
        "applied": outcome.merged.applied,
        "dropped": outcome.merged.dropped,
        "incomplete": outcome.merged.incomplete,
    }


def _aggregate_block(agg: Any) -> dict[str, Any]:
    return {
        "published_from": agg.published_from,
        "rounds": agg.rounds,
        "published": [{"file": c.file, "line": c.line, "severity": c.severity, "text": c.text}
                      for c in agg.published],
    }


def _open_log(path: Path | None):
    if path is None:
        return None
    path.parent.mkdir(parents=True, exist_ok=True)
    return path.open("w", encoding="utf-8")


def _file_exists(tools: ReadOnlyTools):
    def check_file(rel: str) -> bool:
        try:
            return tools.resolve(rel).is_file()
        except Exception:  # any refusal means the file is not usable
            return False

    return check_file


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
