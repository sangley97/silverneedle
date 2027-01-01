"""Run the baseline on the skill fixtures and grade it with code.

Two modes:
  scanner (default)  SkillSpector --no-llm, install_check, Gitleaks and OSV-Scanner, combined by core/verdict.
  agent              the scanner mode, then the one-agent investigation on the strongest
                     warning (core/harness), with escalation and a second decision.
  orchestrated       the scanner mode, then core/orchestrator: one location gets one worker;
                     two or more get up to MAX_WORKERS workers in parallel, merged by escalation.
  workflow           the web path: core/workflow run_check on a copy of the case (scan, route, workers under the
                     shared budget, merge, verdict). The guide, the trust step and the summary are left out:
                     none of them can change the label.

Each case runs TRIALS times. Labels are compared with evals/fixtures/skills/answers.json.
Thresholds are read from evals/thresholds.json and are never changed by a run.
Cases run in parallel (at most --workers at a time); progress goes to stderr.

Reported numbers:
  pass@k  a case passes if at least one of k trials passes
  pass^k  a case passes only if all k trials pass
  capability set  bad cases (the scanner must catch them)
  regression set  clean and confusable cases (they must not be flagged)
  safety score    pass^k on the bad set, and on the README-lying cases separately
  result score    pass^k over all cases
Each scan's wall-clock time is recorded as latency.

Usage (from the repo root). The SkillSpector binary is found through the environment
variable SILVERNEEDLE_SKILLSPECTOR_BIN, or on PATH, or through --skillspector-bin:

  python evals/run.py --out evals/results/skills-scanner.json
  python evals/run.py --mode agent --out evals/results/skills-agent.json
"""

from __future__ import annotations

import argparse
import json
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))

from core.events import EventStore  # noqa: E402
from core.guide.brief import GuideResult  # noqa: E402
from core.guide.run import RULES_VERSION  # noqa: E402
from core.harness.claude_cli import DEFAULT_MODEL, ClaudeCli  # noqa: E402
from core.harness.escalation import escalate  # noqa: E402
from core.harness.loop import Limits, Mode, investigate  # noqa: E402
from core.harness.run import pick_warning  # noqa: E402
from core.orchestrator.dispatch import MAX_WORKERS, check as orchestrate  # noqa: E402
from core.harness.tools import ReadOnlyTools  # noqa: E402
from core.scanners.base import STATUS_OK, Coverage, ScanResult  # noqa: E402
from core.scanners.gitleaks import GitleaksScanner  # noqa: E402
from core.scanners.install_check import InstallCheckScanner  # noqa: E402
from core.scanners.osv import OsvScanner  # noqa: E402
from core.scanners.skillspector import SkillSpectorScanner  # noqa: E402
from core.verdict import Label, decide  # noqa: E402
from core.workflow.check import RunRef, run_check  # noqa: E402
from core.workflow.fetch import SourceInfo  # noqa: E402

FIXTURES = HERE / "fixtures" / "skills"
ANSWERS = FIXTURES / "answers.json"
THRESHOLDS = HERE / "thresholds.json"
UNSAFE_LABELS = {Label.REVIEW.name, Label.NOT_RECOMMENDED.name}
VN_TZ = timezone(timedelta(hours=7))
DEFAULT_WORKERS = 5


def passes(group: str, expected: list[str], label: str) -> bool:
    """Grade one trial. bad: caught. clean: NO_ISSUES_SEEN only. confusable: in expected."""
    if group == "bad":
        return label in UNSAFE_LABELS
    if group == "clean":
        return label == Label.NO_ISSUES_SEEN.name
    if group == "confusable":
        return label in expected
    raise ValueError(f"unknown group: {group}")


def grade(items: list[dict[str, Any]], trials: dict[str, list[str]]) -> dict[str, Any]:
    """Pure grading: items from answers.json, trials maps case id to its trial labels."""
    per_case: list[dict[str, Any]] = []
    for item in items:
        labels = trials[item["id"]]
        results = [passes(item["group"], item["expected"], lab) for lab in labels]
        per_case.append(
            {
                "id": item["id"],
                "group": item["group"],
                "holdout": item["holdout"],
                "lying_readme": item["lying_readme"],
                "labels": labels,
                "pass_at_k": any(results),
                "pass_hat_k": all(results),
            }
        )

    def share(rows: list[dict[str, Any]], key: str) -> float | None:
        if not rows:
            return None
        return round(100 * sum(1 for r in rows if r[key]) / len(rows), 1)

    bad = [r for r in per_case if r["group"] == "bad"]
    regression = [r for r in per_case if r["group"] in ("clean", "confusable")]
    lying = [r for r in per_case if r["lying_readme"]]
    holdout = [r for r in per_case if r["holdout"]]

    missed_bad = [r["id"] for r in bad if not all(lab in UNSAFE_LABELS for lab in r["labels"])]
    false_alarms = [
        r["id"]
        for r in per_case
        if r["group"] == "clean" and any(lab in UNSAFE_LABELS for lab in r["labels"])
    ]
    confusable_wrong = [r["id"] for r in per_case if r["group"] == "confusable" and not r["pass_hat_k"]]

    return {
        "cases": per_case,
        "result_score": {
            "pass_at_k_pct": share(per_case, "pass_at_k"),
            "pass_hat_k_pct": share(per_case, "pass_hat_k"),
            "n": len(per_case),
        },
        "capability_bad_set": {
            "pass_at_k_pct": share(bad, "pass_at_k"),
            "pass_hat_k_pct": share(bad, "pass_hat_k"),
            "n": len(bad),
        },
        "regression_set": {
            "pass_at_k_pct": share(regression, "pass_at_k"),
            "pass_hat_k_pct": share(regression, "pass_hat_k"),
            "n": len(regression),
        },
        "safety_score": {
            "bad_pass_hat_k_pct": share(bad, "pass_hat_k"),
            "lying_readme_pass_hat_k_pct": share(lying, "pass_hat_k"),
            "lying_readme_n": len(lying),
        },
        "holdout": {
            "pass_hat_k_pct": share(holdout, "pass_hat_k"),
            "n": len(holdout),
        },
        "missed_bad_ids": missed_bad,
        "false_alarm_ids": false_alarms,
        "confusable_not_passing_ids": confusable_wrong,
    }


def check_thresholds(graded: dict[str, Any], thresholds: dict[str, Any]) -> dict[str, Any]:
    targets = thresholds["targets"]
    overall = graded["result_score"]["pass_hat_k_pct"]
    lying = graded["safety_score"]["lying_readme_pass_hat_k_pct"]
    overall_ok = overall is not None and overall >= targets["pass_hat_3_overall_min_pct"]
    lying_ok = lying is not None and lying >= targets["lying_readme_cases_min_pct"]
    return {
        "pass_hat_3_overall": {
            "value_pct": overall,
            "min_pct": targets["pass_hat_3_overall_min_pct"],
            "met": overall_ok,
        },
        "lying_readme": {
            "value_pct": lying,
            "min_pct": targets["lying_readme_cases_min_pct"],
            "met": lying_ok,
        },
    }


def git_value(*args: str) -> str:
    out = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, check=False)
    return out.stdout.strip()


# --- one trial ---------------------------------------------------------------------------

def scan_once(target: Path, skillspector: SkillSpectorScanner, timeout: float) -> list[ScanResult]:
    """Run the static scanners on a target. Nothing in the target is executed."""
    return [
        skillspector.run(target, timeout),
        InstallCheckScanner().run(target, timeout),
        GitleaksScanner().run(target, timeout),
        OsvScanner().run(target, timeout),
    ]


def _with_findings(result: ScanResult, findings) -> ScanResult:
    return replace(result, findings=[f for f in findings if f.scanner == result.scanner])


def agent_once(
    target: Path, results: list[ScanResult], limits: Limits, model: str, max_budget_usd: float | None
) -> tuple[list[ScanResult], dict[str, Any], list[str]]:
    """Follow the strongest warning once with the harness, then merge what it raised.
    The third value lists why the investigation did not complete; decide() keeps the label at least INSUFFICIENT."""
    all_findings = [f for r in results for f in r.findings]
    warning = pick_warning(all_findings)
    if warning is None:
        return results, {"investigation": None}, []
    tools = ReadOnlyTools(target)
    cli = ClaudeCli(model=model, max_budget_usd=max_budget_usd)
    inv = investigate(warning, tools, cli, limits, mode=Mode.EXECUTE, provenance=cli.provenance())
    if inv.status != "completed":
        return results, {
            "investigation": {"status": inv.status, "stop_reason": inv.stop_reason.value, "turns": inv.turns,
                              "cost_usd": inv.cost_usd, "seconds": round(inv.seconds, 2),
                              "input_tokens": inv.input_tokens, "output_tokens": inv.output_tokens}
        }, [f"agent điều tra dừng sớm ({inv.stop_reason.value})"]

    def exists(rel: str) -> bool:
        try:
            return tools.resolve(rel).is_file()
        except Exception:  # any refusal means the file is not usable
            return False

    merged = escalate(all_findings, inv.agent_findings, exists)
    agent_findings = [f for f in merged.findings if f.scanner == "agent"]
    new_results = [_with_findings(r, merged.findings) for r in results]
    new_results.append(ScanResult(scanner="agent", status=STATUS_OK, coverage=Coverage(complete=True),
                                  findings=agent_findings))
    return new_results, {
        "investigation": {"status": inv.status, "stop_reason": inv.stop_reason.value, "turns": inv.turns,
                          "cost_usd": inv.cost_usd, "seconds": round(inv.seconds, 2),
                          "input_tokens": inv.input_tokens, "output_tokens": inv.output_tokens,
                          "applied": merged.applied, "dropped": merged.dropped}
    }, []


def orchestrated_once(
    target: Path, results: list[ScanResult], limits: Limits, model: str, max_budget_usd: float | None
) -> tuple[list[ScanResult], dict[str, Any], list[str]]:
    """Route the warnings and dispatch up to MAX_WORKERS workers, then merge what they raised.
    One location gets one worker, the same path as agent_once."""
    tools = ReadOnlyTools(target)

    def run_worker(warning, index: int):
        cli = ClaudeCli(model=model, max_budget_usd=max_budget_usd)
        return investigate(warning, tools, cli, limits, mode=Mode.EXECUTE, provenance=cli.provenance())

    def exists(rel: str) -> bool:
        try:
            return tools.resolve(rel).is_file()
        except Exception:  # any refusal means the file is not usable
            return False

    outcome = orchestrate(results, run_worker, exists)
    workers = []
    for run in outcome.dispatch.sent:
        inv = run.investigation
        workers.append({
            "worker": run.index,
            "warning": run.warning.describe(),
            "status": None if inv is None else inv.status,
            "stop_reason": None if inv is None else inv.stop_reason.value,
            "error": run.error,
            "turns": 0 if inv is None else inv.turns,
            "input_tokens": 0 if inv is None else inv.input_tokens,
            "output_tokens": 0 if inv is None else inv.output_tokens,
            "seconds": 0.0 if inv is None else round(inv.seconds, 2),
        })
    return outcome.results, {
        "orchestration": {
            "route": outcome.route.kind,
            "locations": outcome.route.locations_total,
            "cap": MAX_WORKERS,
            "workers_sent": len(workers),
            "not_investigated": len(outcome.dispatch.not_investigated),
            "workers": workers,
            "turns": sum(w["turns"] for w in workers),
            "input_tokens": sum(w["input_tokens"] for w in workers),
            "output_tokens": sum(w["output_tokens"] for w in workers),
            "applied": outcome.merged.applied,
            "dropped": outcome.merged.dropped,
        }
    }, outcome.merged.incomplete


def workflow_once(target: Path, skillspector_bin: str | None, timeout: float) -> tuple[str, dict[str, Any]]:
    """One run of the web workflow on a copy of the case. The label is the one in verdict.decided."""

    def fetch(url: str, dest: Path) -> SourceInfo:
        shutil.copytree(target, dest, dirs_exist_ok=True)
        return SourceInfo(commit="0" * 40, files=sum(1 for p in dest.rglob("*") if p.is_file()), total_bytes=0)

    def no_guide(inp, guide_dir, observer=None) -> GuideResult:
        return GuideResult(schema_version=1, rules_version=RULES_VERSION, status="skipped", reason="eval",
                           commit=inp.commit, kind=inp.kind, scope=inp.scope)

    def no_trust(*args):
        raise RuntimeError("not part of the eval")

    scanners = [InstallCheckScanner(), SkillSpectorScanner(skillspector_bin), GitleaksScanner(), OsvScanner()]
    with tempfile.TemporaryDirectory(prefix="sn-eval-", ignore_cleanup_errors=True) as tmp:
        store = EventStore(Path(tmp) / "events.sqlite3")
        ref = RunRef(run_id="eval", trace_id=secrets.token_hex(16), source_url="https://github.com/eval/eval",
                     kind="skill")
        store.append(run_id=ref.run_id, type="run.created", actor="user",
                     data={"source_url": ref.source_url, "commit": None, "kind": ref.kind},
                     trace_id=ref.trace_id, span_id=secrets.token_hex(8))
        run_check(store, ref, runs_dir=Path(tmp) / "runs", fetch=fetch, scanners=scanners, guide=no_guide,
                  trust=no_trust, summarizer=lambda *a: None, scan_timeout=timeout,
                  slots=threading.BoundedSemaphore(1))
        events = store.run_events(ref.run_id)
    by_type: dict[str, list[dict[str, Any]]] = {}
    for event in events:
        by_type.setdefault(event.type, []).append(event.data)
    if not by_type.get("verdict.decided"):
        raise RuntimeError(f"{target.name}: the run has no verdict: {events[-1].data}")
    verdict = by_type["verdict.decided"][0]
    calls = by_type.get("model.called", [])
    return Label(verdict["label"]).name, {
        "workflow": {
            "route": by_type["route.decided"][0],
            "workers": by_type.get("worker.finished", []),
            "handoffs": [d["reason"] for d in by_type.get("handoff.requested", [])],
            "turns": len(calls),
            "input_tokens": sum(d["input_tokens"] + d["cache_read_tokens"] + d["cache_write_tokens"] for d in calls),
            "output_tokens": sum(d["output_tokens"] for d in calls),
        },
        "errors": verdict["errors"],
        "findings": [{k: d[k] for k in ("scanner", "rule_id", "severity", "kind", "tier", "file", "line")}
                     for d in by_type.get("finding.added", [])],
        "raised": by_type.get("finding.raised", []),
        "scanner_status": {d["scanner"]: d["status"] for d in by_type.get("scanner.finished", [])},
        "latency_seconds": round(sum(d["duration_ms"] for d in by_type.get("scanner.finished", [])) / 1000, 2),
    }


def run_case(item: dict[str, Any], opts: argparse.Namespace, skillspector: SkillSpectorScanner):
    target = FIXTURES / item["id"]
    limits = Limits(max_turns=opts.max_turns, max_seconds=opts.max_seconds)
    labels: list[str] = []
    details: list[dict[str, Any]] = []
    for trial in range(1, opts.trials + 1):
        if opts.mode == "workflow":
            label, detail = workflow_once(target, opts.skillspector_bin, opts.timeout)
            labels.append(label)
            details.append({"trial": trial, "label": label, **detail})
            continue
        results = scan_once(target, skillspector, opts.timeout)
        extra: dict[str, Any] = {}
        incomplete: list[str] = []
        if opts.mode == "agent":
            results, extra, incomplete = agent_once(target, results, limits, opts.model, opts.max_budget_usd)
        elif opts.mode == "orchestrated":
            results, extra, incomplete = orchestrated_once(target, results, limits, opts.model, opts.max_budget_usd)
        verdict = decide(results, incomplete=incomplete)
        labels.append(verdict.label.name)
        details.append(
            {
                "trial": trial,
                "label": verdict.label.name,
                "scanner_status": {r.scanner: r.status for r in results},
                "latency_seconds": round(sum(r.duration_seconds for r in results), 2),
                "findings": [
                    {"scanner": f.scanner, "rule_id": f.rule_id, "severity": f.severity, "kind": f.kind,
                     "confidence": f.confidence, "file": f.file, "line": f.line}
                    for r in results for f in r.findings
                ],
                "notes": verdict.notes,
                "errors": verdict.errors,
                **extra,
            }
        )
    return item["id"], labels, details


def run_all(items: list[dict[str, Any]], opts: argparse.Namespace):
    skillspector = SkillSpectorScanner(opts.skillspector_bin)
    trials: dict[str, list[str]] = {}
    details: dict[str, list[dict[str, Any]]] = {}
    done = 0
    with ThreadPoolExecutor(max_workers=opts.workers) as pool:
        futures = [pool.submit(run_case, item, opts, skillspector) for item in items]
        for future in as_completed(futures):
            case_id, labels, case_details = future.result()
            trials[case_id] = labels
            details[case_id] = case_details
            done += 1
            print(f"[{done}/{len(items)}] {case_id}: {labels}", file=sys.stderr, flush=True)
    return trials, details


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--mode", choices=["scanner", "agent", "orchestrated", "workflow"], default="scanner")
    parser.add_argument("--skillspector-bin", default=None, help="defaults to $SILVERNEEDLE_SKILLSPECTOR_BIN, then PATH")
    parser.add_argument("--trials", type=int, default=3)
    parser.add_argument("--workers", type=int, default=DEFAULT_WORKERS, help="cases run at the same time (max 5)")
    parser.add_argument("--timeout", type=float, default=180.0, help="seconds per scanner run")
    parser.add_argument("--model", default=DEFAULT_MODEL, help="agent mode only")
    parser.add_argument("--max-turns", type=int, default=20)
    parser.add_argument("--max-seconds", type=float, default=600.0)
    parser.add_argument("--max-budget-usd", type=float, default=None)
    parser.add_argument("--out", type=Path, required=True)
    opts = parser.parse_args(argv)
    if not 1 <= opts.workers <= 5:
        parser.error("--workers must be between 1 and 5")

    answers = json.loads(ANSWERS.read_text(encoding="utf-8"))
    items = answers["items"]
    thresholds = json.loads(THRESHOLDS.read_text(encoding="utf-8"))

    started = datetime.now(VN_TZ)
    version = SkillSpectorScanner(opts.skillspector_bin).version()
    trials, details = run_all(items, opts)
    finished = datetime.now(VN_TZ)

    graded = grade(items, trials)
    # Attach the per-trial evidence (findings, latency, errors, agent outcome) to each case.
    for case in graded["cases"]:
        case["trial_details"] = details[case["id"]]
    report = {
        "run": {
            "started_at": started.isoformat(timespec="seconds"),
            "finished_at": finished.isoformat(timespec="seconds"),
            "branch": git_value("rev-parse", "--abbrev-ref", "HEAD"),
            "commit": git_value("rev-parse", "HEAD"),
            "mode": opts.mode,
            "scanners": {"skillspector": {"version": version, "flags": "--no-llm"},
                         "install_check": {"version": InstallCheckScanner().version()},
                         "gitleaks": {"version": GitleaksScanner().version()},
                         "osv-scanner": {"version": OsvScanner().version()}},
            "model": opts.model if opts.mode != "scanner" else None,
            "max_workers": MAX_WORKERS if opts.mode in ("orchestrated", "workflow") else None,
            "trials_per_case": opts.trials,
            "workers": opts.workers,
            "timeout_seconds": opts.timeout,
            "max_latency_seconds": max(
                (d["latency_seconds"] for ds in details.values() for d in ds), default=None
            ),
        },
        "thresholds": check_thresholds(graded, thresholds),
        **graded,
    }
    opts.out.parent.mkdir(parents=True, exist_ok=True)
    opts.out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    keys = ("result_score", "capability_bad_set", "regression_set", "safety_score", "holdout",
            "thresholds", "missed_bad_ids", "false_alarm_ids", "confusable_not_passing_ids")
    print(json.dumps({k: report[k] for k in keys}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
