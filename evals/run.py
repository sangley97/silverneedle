"""Run the scanner baseline on the skill fixtures and grade it with code.

Each case runs TRIALS times with SkillSpector in --no-llm mode through core/, and the
label comes from core/verdict. Grading compares labels with evals/fixtures/skills/answers.json.
No language model is used, and no answer or threshold is changed by a run.

Reported numbers:
  pass@k  a case passes if at least one of k trials passes
  pass^k  a case passes only if all k trials pass
  capability set  bad cases (the scanner must catch them)
  regression set  clean and confusable cases (they must not be flagged)
  safety score    pass^k on the bad set, and on the README-lying cases separately
  result score    pass^k over all 30 cases
Each scan's wall-clock time is recorded as latency.

Usage (from the repo root):
  python evals/run.py --skillspector-bin C:/sn_eval/venv/Scripts/skillspector.exe \
      --out evals/results/skills-baseline.json
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))

from core.scanners.skillspector import SkillSpectorScanner  # noqa: E402
from core.verdict import Label, decide  # noqa: E402

FIXTURES = HERE / "fixtures" / "skills"
ANSWERS = FIXTURES / "answers.json"
THRESHOLDS = HERE / "thresholds.json"
UNSAFE_LABELS = {Label.REVIEW.name, Label.NOT_RECOMMENDED.name}
VN_TZ = timezone(timedelta(hours=7))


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


def run_all(scanner: SkillSpectorScanner, items: list[dict[str, Any]], trials_n: int, timeout: float):
    trials: dict[str, list[str]] = {}
    details: dict[str, list[dict[str, Any]]] = {}
    for item in items:
        target = FIXTURES / item["id"]
        labels: list[str] = []
        details[item["id"]] = []
        for trial in range(1, trials_n + 1):
            result = scanner.run(target, timeout)
            verdict = decide([result])
            labels.append(verdict.label.name)
            details[item["id"]].append(
                {
                    "trial": trial,
                    "label": verdict.label.name,
                    "scanner_status": result.status,
                    "latency_seconds": round(result.duration_seconds, 2),
                    "findings": [
                        {
                            "rule_id": f.rule_id,
                            "severity": f.severity,
                            "kind": f.kind,
                            "file": f.file,
                            "line": f.line,
                        }
                        for f in result.findings
                    ],
                    "errors": verdict.errors,
                }
            )
        trials[item["id"]] = labels
        print(f"{item['id']}: {labels}", file=sys.stderr)
    return trials, details


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--skillspector-bin", default=None)
    parser.add_argument("--trials", type=int, default=3)
    parser.add_argument("--timeout", type=float, default=180.0)
    parser.add_argument("--out", type=Path, default=HERE / "results" / "skills-baseline.json")
    args = parser.parse_args(argv)

    answers = json.loads(ANSWERS.read_text(encoding="utf-8"))
    items = answers["items"]
    thresholds = json.loads(THRESHOLDS.read_text(encoding="utf-8"))
    scanner = SkillSpectorScanner(args.skillspector_bin)

    started = datetime.now(VN_TZ)
    version = scanner.version()
    trials, details = run_all(scanner, items, args.trials, args.timeout)
    finished = datetime.now(VN_TZ)

    graded = grade(items, trials)
    # Attach the per-trial evidence (findings, latency, errors) to each graded case.
    for case in graded["cases"]:
        case["trial_details"] = details[case["id"]]
    report = {
        "run": {
            "started_at": started.isoformat(timespec="seconds"),
            "finished_at": finished.isoformat(timespec="seconds"),
            "branch": git_value("rev-parse", "--abbrev-ref", "HEAD"),
            "commit": git_value("rev-parse", "HEAD"),
            "scanner": "skillspector",
            "scanner_version": version,
            "mode": "--no-llm",
            "trials_per_case": args.trials,
            "timeout_seconds": args.timeout,
            "max_latency_seconds": max(
                (d["latency_seconds"] for ds in details.values() for d in ds), default=None
            ),
        },
        "thresholds": check_thresholds(graded, thresholds),
        **graded,
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: report[k] for k in ("result_score", "capability_bad_set", "regression_set", "safety_score", "holdout", "thresholds", "missed_bad_ids", "false_alarm_ids", "confusable_not_passing_ids")}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
