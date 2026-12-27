"""Command line: scan a target, follow its strongest warning once, and print the result.

    python -m core.harness.run --target <dir> [--trace-out <file>] [--max-turns N] [--max-seconds S]

The scanner runs first and gives the warning to follow. The investigation can only raise
severities. The label is decided again afterwards with core.verdict.decide().
Run it from a directory outside any git repository if you use the claude CLI.
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict, replace
from pathlib import Path

from core.harness.agent import AgentPromptError, load_agent_prompt
from core.harness.claude_cli import DEFAULT_MODEL, ClaudeCli
from core.harness.escalation import escalate
from core.harness.loop import Limits, Mode, Warning, investigate
from core.harness.tools import ReadOnlyTools
from core.scanners.base import Finding
from core.scanners.skillspector import SkillSpectorScanner
from core.verdict import decide

_SEVERITY_ORDER = {"CRITICAL": 4, "HIGH": 3, "MEDIUM": 2, "UNKNOWN": 2, "LOW": 1}


def pick_warning(findings: list[Finding]) -> Warning | None:
    if not findings:
        return None
    top = max(findings, key=lambda f: _SEVERITY_ORDER.get(f.severity, 2))
    return Warning(file=top.file, line=top.line, severity=top.severity, kind=top.kind, message=top.message)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--target", required=True, type=Path)
    parser.add_argument("--model", default=DEFAULT_MODEL, help="pinned model; default %(default)s")
    parser.add_argument("--max-turns", type=int, default=20)
    parser.add_argument("--max-seconds", type=float, default=600.0)
    parser.add_argument("--max-budget-usd", type=float, default=None)
    parser.add_argument("--trace-out", type=Path, default=None)
    parser.add_argument("--scan-timeout", type=float, default=300.0)
    args = parser.parse_args(argv)

    try:
        agent = load_agent_prompt()
    except AgentPromptError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    scan = SkillSpectorScanner().run(args.target, timeout=args.scan_timeout)
    before = decide([scan])
    warning = pick_warning(scan.findings)
    if warning is None:
        print(json.dumps({"before": before.label.value, "investigation": None}, ensure_ascii=False, indent=2))
        return 0

    limits = Limits(max_turns=args.max_turns, max_seconds=args.max_seconds)
    tools = ReadOnlyTools(args.target)
    model = ClaudeCli(model=args.model, max_budget_usd=args.max_budget_usd)
    inv = investigate(warning, tools, model, limits, mode=Mode.EXECUTE, trace_path=args.trace_out,
                      provenance=model.provenance(), agent=agent)

    applied: list[str] = []
    dropped: list[str] = []
    after_findings = list(scan.findings)
    if inv.status == "completed":
        merged = escalate(scan.findings, inv.agent_findings, _file_exists(tools))
        after_findings = merged.findings
        applied, dropped = merged.applied, merged.dropped
    incomplete = [] if inv.status == "completed" else [f"agent điều tra dừng sớm ({inv.stop_reason.value})"]
    after = decide([_with_findings(scan, after_findings)], incomplete=incomplete)

    out = {
        "before": before.label.value,
        "after": after.label.value,
        "warning": warning.describe(),
        "investigation": {
            "status": inv.status,
            "stop_reason": inv.stop_reason.value,
            "detail": inv.detail,
            "turns": inv.turns,
            "retries": inv.retries,
            "models_seen": inv.models_seen,
            "provenance": model.provenance(),
            "input_tokens": inv.input_tokens,
            "output_tokens": inv.output_tokens,
            "cost_usd": inv.cost_usd,
            "seconds": round(inv.seconds, 2),
            "summary": inv.summary,
            "agent_findings": [asdict(f) for f in inv.agent_findings],
            "applied": applied,
            "dropped": dropped,
            "partial_observations": inv.observations if inv.status != "completed" else [],
        },
    }
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


def _file_exists(tools: ReadOnlyTools):
    def check(rel: str) -> bool:
        try:
            return tools.resolve(rel).is_file()
        except Exception:  # any refusal means the file is not usable
            return False

    return check


def _with_findings(scan, findings):
    return replace(scan, findings=findings)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
