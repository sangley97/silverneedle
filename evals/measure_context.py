"""Measure the context sent per turn, before and after compaction, on the same investigation cases.

The script runs the investigator on each case with the default limits and the pinned model, once
per trial. It imports core from --repo, so the same file measures two trees: the "before" tree
(the branch point) and the "after" tree (with context compaction). Each arm is written to JSON:

  python evals/measure_context.py run --repo <tree> --arm before --out <file.json>
  python evals/measure_context.py run --repo <tree> --arm after  --out <file.json>
  python evals/measure_context.py compare <before.json> <after.json> --out evals/results/context-a05.json

Context per turn = input_tokens, which already includes the CLI's cache reads and cache writes.
Every trial is kept, including trials that stopped early or failed.
Cases: evals/context/samples.json. A case is correct when the run completed and one finding
names the expected file.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
SAMPLES = HERE / "context" / "samples.json"


def _import_core(repo: Path):
    sys.path.insert(0, str(repo))
    import core  # noqa: F401

    if Path(core.__file__).resolve().parents[1] != repo.resolve():
        raise SystemExit(f"core was imported from {core.__file__}, not from {repo}")


def cmd_run(args: argparse.Namespace) -> int:
    repo = Path(args.repo).resolve()
    _import_core(repo)
    from core.harness.agent import load_agent_prompt
    from core.harness.claude_cli import DEFAULT_MODEL, ClaudeCli
    from core.harness.loop import Limits, Mode, investigate
    from core.harness.run import pick_warning
    from core.harness.tools import ReadOnlyTools
    from core.scanners.skillspector import SkillSpectorScanner

    spec = json.loads(SAMPLES.read_text(encoding="utf-8"))
    agent = load_agent_prompt()
    model = ClaudeCli(model=DEFAULT_MODEL)
    scanner = SkillSpectorScanner()
    base = SAMPLES.parent
    cases = []
    for case in spec["cases"]:
        target = (base / case["target"]).resolve()
        scan = scanner.run(target, timeout=300.0)
        warning = pick_warning(scan.findings)
        if warning is None:
            raise SystemExit(f"case {case['id']}: the scanner gave no warning to follow")
        cases.append((case, target, warning))

    # The before tree has neither argument, so each option is passed only when it is given.
    extra = {} if args.keep_full is None else {"keep_full": args.keep_full}
    if args.compact_at is not None:
        extra["compact_at"] = args.compact_at
    jobs = [(case, target, warning, trial) for trial in range(1, args.trials + 1) for case, target, warning in cases]

    def one(job):
        case, target, warning, trial = job
        started = time.monotonic()
        base_row = {"case": case["id"], "trial": trial, "warning": warning.describe()}
        try:
            inv = investigate(warning, ReadOnlyTools(target), model, Limits(), mode=Mode.EXECUTE,
                              agent=agent, **extra)
        except Exception as exc:  # a failed trial is recorded, not dropped
            return {**base_row, "error": f"{type(exc).__name__}: {exc}", "correct": False,
                    "seconds": round(time.monotonic() - started, 2)}
        files = {f.file for f in inv.agent_findings}
        turns = [
            {"turn": row.get("turn"), "input_tokens": row.get("input_tokens"),
             "output_tokens": row.get("output_tokens"), "outcome": row.get("outcome"),
             "asked": row.get("asked"), "note": row.get("note"),
             "prompt_chars": row.get("prompt_chars"), "compacted": row.get("compacted")}
            for row in inv.trace
        ]
        return {
            **base_row,
            "stop_reason": inv.stop_reason.value,
            "status": inv.status,
            "turns": inv.turns,
            "input_tokens_total": inv.input_tokens,
            "output_tokens_total": inv.output_tokens,
            "context_max": max((t["input_tokens"] or 0 for t in turns), default=0),
            "prompt_chars_max": max((t["prompt_chars"] or 0 for t in turns), default=0),
            "compacted_turns": sum(1 for t in turns if t["compacted"]),
            "per_turn": turns,
            "findings_files": sorted(files),
            "correct": inv.status == "completed" and case["expect_file"] in files,
            "seconds": round(inv.seconds, 2),
        }

    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        rows = list(pool.map(one, jobs))

    commit = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=repo, capture_output=True,
                            text=True, check=False).stdout.strip()
    out = {
        "arm": args.arm,
        "tree_commit": commit,
        "model": DEFAULT_MODEL,
        "agent_sha256": agent.sha256,
        "trials_per_case": args.trials,
        "limits": {"max_turns": Limits().max_turns},
        "keep_full": args.keep_full,  # None: every result verbatim (the default, and the before tree)
        "compact_at": args.compact_at,  # None: compaction off (the before tree, and the default)
        "trials": rows,
    }
    Path(args.out).write_text(json.dumps(out, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    ok = sum(1 for r in rows if r.get("correct"))
    print(f"{args.arm}: {len(rows)} trials, {ok} correct, written to {args.out}")
    return 0


def cmd_compare(args: argparse.Namespace) -> int:
    arms = {name: json.loads(Path(path).read_text(encoding="utf-8")) for name, path in
            (("before", args.before), ("after", args.after))}

    def summary(arm):
        rows = arm["trials"]
        done = [r for r in rows if "error" not in r]
        turns_long = [r for r in done if r["turns"] >= 6]
        right = [r for r in done if r.get("correct")]
        return {
            "tree_commit": arm["tree_commit"],
            "trials": len(rows),
            "errors": len(rows) - len(done),
            "correct": sum(1 for r in rows if r.get("correct")),
            "context_max_mean": _mean([r["context_max"] for r in done]),
            "prompt_chars_max_mean": _mean([r["prompt_chars_max"] for r in done if "prompt_chars_max" in r]),
            "trials_with_compaction": sum(1 for r in done if r.get("compacted_turns")),
            "compacted_turns_total": sum(r.get("compacted_turns", 0) for r in done),
            "context_max_worst": max((r["context_max"] for r in done), default=None),
            "tokens_per_investigation_mean": _mean([r["input_tokens_total"] + r["output_tokens_total"] for r in done]),
            # The same two numbers over the correct trials only.
            "context_max_mean_correct": _mean([r["context_max"] for r in right]),
            "tokens_per_investigation_mean_correct": _mean(
                [r["input_tokens_total"] + r["output_tokens_total"] for r in right]),
            "turns_mean": _mean([r["turns"] for r in done]),
            "trials_with_6_or_more_turns": len(turns_long),
            "per_case": {
                case: {
                    "trials": [{"trial": r["trial"], "turns": r.get("turns"), "context_max": r.get("context_max"),
                                "input_tokens_total": r.get("input_tokens_total"), "correct": r.get("correct"),
                                "stop_reason": r.get("stop_reason"), "error": r.get("error")}
                               for r in rows if r["case"] == case],
                }
                for case in sorted({r["case"] for r in rows})
            },
        }

    before, after = summary(arms["before"]), summary(arms["after"])
    result = {
        "before": before,
        "after": after,
        "change": {
            "context_max_mean_pct": _pct(before["context_max_mean"], after["context_max_mean"]),
            "tokens_per_investigation_mean_pct": _pct(before["tokens_per_investigation_mean"],
                                                      after["tokens_per_investigation_mean"]),
            "context_max_mean_correct_pct": _pct(before["context_max_mean_correct"],
                                                 after["context_max_mean_correct"]),
            "tokens_per_investigation_mean_correct_pct": _pct(before["tokens_per_investigation_mean_correct"],
                                                              after["tokens_per_investigation_mean_correct"]),
        },
        "source": {"before": Path(args.before).name, "after": Path(args.after).name},
    }
    Path(args.out).write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result["change"], indent=2))
    print(f"correct: before {before['correct']}/{before['trials']}, after {after['correct']}/{after['trials']}")
    return 0


def _mean(values):
    values = [v for v in values if v is not None]
    return round(sum(values) / len(values), 1) if values else None


def _pct(before, after):
    if not before or after is None:
        return None
    return round((after - before) / before * 100, 1)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)
    run = sub.add_parser("run")
    run.add_argument("--repo", required=True)
    run.add_argument("--arm", required=True, choices=["before", "after"])
    run.add_argument("--out", required=True)
    run.add_argument("--trials", type=int, default=3)
    run.add_argument("--workers", type=int, default=3)
    run.add_argument("--keep-full", type=int, default=None, help="newest results kept verbatim (after tree only)")
    run.add_argument("--compact-at", type=float, default=None,
                     help="share of the prompt budget at which compaction starts (after tree only)")
    run.set_defaults(func=cmd_run)
    cmp_ = sub.add_parser("compare")
    cmp_.add_argument("before")
    cmp_.add_argument("after")
    cmp_.add_argument("--out", required=True)
    cmp_.set_defaults(func=cmd_compare)
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
