"""The guide step: the writer drafts points, the reviewer checks each point, code keeps what passes.

Order and rules:
  1. The writer reads the target folder and replies with points and unknown items. Every point
     must cite file, line and quote. The gate checks each citation against the file before the
     report is accepted; a bad citation sends the reply back once (format retry).
  2. Code removes points that judge safety ("an toàn" and similar). Those words are a verdict,
     and the verdict is code's job.
  3. The reviewer reads the surviving points and says whether each one is supported by its
     cited lines. It can only remove points. A point with no verdict is removed.
  4. Code writes result.json with the kept points grouped by section, the unknown items and
     the checks it ran.

The guide never reaches core/verdict. A failed or skipped guide leaves the label unchanged.
"""

from __future__ import annotations

import json
import random
import shutil
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from core.guide.brief import Brief, GuideResult, GuideInput
from core.guide.loop import AgentOutcome, run_agent
from core.guide.schema import (
    SECTIONS,
    Draft,
    Point,
    Review,
    parse_draft_reply,
    parse_review_reply,
)
from core.harness.agent import AGENT_DIR, load_agent_prompt
from core.harness.claude_cli import DEFAULT_MODEL, ClaudeCli
from core.harness.loop import Limits, ModelCaller, StopReason
from core.harness.tools import ReadOnlyTools, ToolError

WRITER_FILE = "guide-writer.md"
REVIEWER_FILE = "reviewer.md"
WRITER_LIMITS = Limits(max_turns=12, max_seconds=300.0, max_tokens=300_000)
REVIEWER_LIMITS = Limits(max_turns=8, max_seconds=240.0, max_tokens=200_000)

# Words that judge the project. They are removed from the guide, because the label decides safety.
JUDGEMENT_WORDS = ("an toàn", "không có rủi ro", "không nguy hiểm", "đáng tin", "không độc hại")

SCHEMA_VERSION = 1


def is_judgement(text: str) -> bool:
    lowered = text.lower()
    return any(word in lowered for word in JUDGEMENT_WORDS)


def draft_gate(tools: ReadOnlyTools) -> Callable[[Any], str | None]:
    """A draft is accepted only when every citation names a real file, a real line and the quote on it."""

    def gate(draft: Draft) -> str | None:
        for point in draft.points:
            for cite in point.citations:
                problem = _citation_problem(tools, cite.file, cite.line, cite.quote)
                if problem:
                    return problem
        return None

    return gate


def _citation_problem(tools: ReadOnlyTools, file: str, line: int, quote: str) -> str | None:
    try:
        real = tools.resolve(file)
    except ToolError:
        return f"file is outside the target: {file}"
    if not real.is_file():
        return f"file does not exist: {file}"
    try:
        lines, _ = tools.file_lines(real)
    except ToolError as exc:
        return f"{file}: {exc}"
    if line > len(lines):
        return f"{file} has {len(lines)} lines, so line {line} does not exist"
    needle = quote.strip()
    if needle and needle in lines[line - 1]:
        return None
    elsewhere = [n for n, text in enumerate(lines, start=1) if needle and needle in text]
    if elsewhere:
        where = ", ".join(str(n) for n in elsewhere[:5])
        return f"the quote is on line {where} of {file}, not line {line}"
    return f"the quote was not found in {file}"


def review_gate(expected: int) -> Callable[[Any], str | None]:
    def gate(review: Review) -> str | None:
        seen = [v.index for v in review.verdicts]
        if len(seen) != len(set(seen)):
            return "a point number has two verdicts"
        if set(seen) != set(range(1, expected + 1)):
            return f"give exactly one verdict for each point number 1 to {expected}"
        return None

    return gate


def writer_task(inp: GuideInput) -> str:
    return "\n".join([
        f"Write a beginner guide in Vietnamese for this {inp.kind}, using only the files in the target folder.",
        f"Kind: {inp.kind}",
        f"Commit: {inp.commit or 'unknown'}",
        f"Scope: {inp.scope if inp.scope != '.' else 'the whole repository'}",
        "Sections: what, when, start, features, cautions. Use unknown for anything the files do not say.",
    ])


def reviewer_task(points: list[Point]) -> str:
    lines = ["Check each numbered point against its cited lines in the target folder."]
    for number, point in enumerate(points, start=1):
        lines.append(f"{number}. [{point.section}] {point.text}")
        for cite in point.citations:
            lines.append(f"   cites {cite.file}:{cite.line} quote: {cite.quote}")
    return "<draft>\n" + _escape("\n".join(lines), "draft") + "\n</draft>"


def _escape(text: str, tag: str) -> str:
    return text.replace(f"</{tag}", f"<\\/{tag}")


def write_guide(
    inp: GuideInput,
    run_dir: Path,
    model: ModelCaller,
    *,
    writer_limits: Limits = WRITER_LIMITS,
    reviewer_limits: Limits = REVIEWER_LIMITS,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
    rng: random.Random | None = None,
) -> GuideResult:
    """Run writer, filter and reviewer. Never changes the label; returns what the page should show."""
    writer = load_agent_prompt(AGENT_DIR / WRITER_FILE)
    reviewer = load_agent_prompt(AGENT_DIR / REVIEWER_FILE)
    guide_dir = run_dir
    guide_dir.mkdir(parents=True, exist_ok=True)
    tools = ReadOnlyTools(inp.source)
    provenance = {"model_requested": DEFAULT_MODEL}

    _write_brief(guide_dir / "brief-writer.json", Brief(
        agent=writer.name, goal=writer_task(inp), kind=inp.kind, commit=inp.commit,
        scope=inp.scope, tools=writer.tools, output="guide-draft-v1",
    ))
    draft_run = run_agent(
        "guide-writer", writer, tools, model, writer_task(inp), parse_draft_reply, draft_gate(tools),
        writer_limits, clock=clock, sleep=sleep, rng=rng,
        trace_path=guide_dir / "trace.jsonl", provenance=provenance,
    )
    agents = {"writer": _agent_row(draft_run)}
    if not draft_run.completed:
        return _result(inp, "failed", f"agent viết hướng dẫn dừng sớm ({draft_run.stop_reason.value}): {draft_run.detail}",
                       agents=agents)

    draft: Draft = draft_run.report
    checks: list[dict[str, Any]] = [{"name": "citations_checked", "passed": True, "detail": "mọi trích dẫn khớp file và dòng"}]
    points = [p for p in draft.points if not is_judgement(p.text)]
    unknown = [u for u in draft.unknown if not is_judgement(u)]
    removed_wording = len(draft.points) - len(points) + len(draft.unknown) - len(unknown)
    checks.append({"name": "judgement_wording_removed", "passed": True, "count": removed_wording})

    if not points:
        return _result(inp, "failed", "không có ý nào đủ căn cứ để đưa vào hướng dẫn", unknown=unknown,
                       checks=checks, agents=agents)

    _write_brief(guide_dir / "brief-reviewer.json", Brief(
        agent=reviewer.name, goal="Mark each drafted point supported or not by its cited lines.",
        kind=inp.kind, commit=inp.commit, scope=inp.scope, tools=reviewer.tools, output="guide-review-v1",
    ))
    review_run = run_agent(
        "reviewer", reviewer, tools, model, reviewer_task(list(points)), parse_review_reply,
        review_gate(len(points)), reviewer_limits, clock=clock, sleep=sleep, rng=rng,
        trace_path=guide_dir / "trace.jsonl", provenance=provenance,
    )
    agents["reviewer"] = _agent_row(review_run)
    if not review_run.completed:
        return _result(inp, "failed", f"soát lại dừng sớm ({review_run.stop_reason.value}): {review_run.detail}",
                       unknown=unknown, checks=checks, agents=agents)

    review: Review = review_run.report
    supported = {v.index for v in review.verdicts if v.supported}
    kept = [p for i, p in enumerate(points, start=1) if i in supported]
    checks.append({"name": "reviewer_checked", "passed": True, "count": len(points) - len(kept),
                   "detail": "số ý bị soát lại loại bỏ"})
    if not kept:
        return _result(inp, "failed", "soát lại không giữ lại ý nào", unknown=unknown, checks=checks, agents=agents)
    return _result(inp, "done", "hoàn tất", points=kept, unknown=unknown, checks=checks, agents=agents)


def _agent_row(outcome: AgentOutcome) -> dict[str, Any]:
    return {"agent": outcome.name, "stop_reason": outcome.stop_reason.value, "turns": outcome.turns}


def _result(
    inp: GuideInput,
    status: str,
    reason: str,
    *,
    points: list[Point] | None = None,
    unknown: list[str] | None = None,
    checks: list[dict[str, Any]] | None = None,
    agents: dict[str, Any] | None = None,
) -> GuideResult:
    sections: dict[str, list[dict[str, Any]]] = {key: [] for key in SECTIONS}
    for point in points or []:
        sections[point.section].append({
            "text": point.text,
            "citations": [{"file": c.file, "line": c.line, "quote": c.quote} for c in point.citations],
        })
    return GuideResult(
        schema_version=SCHEMA_VERSION,
        status=status,
        reason=reason,
        commit=inp.commit,
        kind=inp.kind,
        scope=inp.scope,
        sections=sections,
        unknown=list(unknown or []),
        checks=list(checks or []),
        agents=dict(agents or {}),
    )


def _write_brief(path: Path, brief: Brief) -> None:
    path.write_text(json.dumps(brief.to_dict(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def record_guide(run_dir: Path, result: GuideResult) -> None:
    """Write result.json. The API reads this file; the reason it holds is shown to the reader."""
    run_dir.mkdir(parents=True, exist_ok=True)
    tmp = run_dir / "result.json.tmp"
    tmp.write_text(json.dumps(result.to_dict(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(run_dir / "result.json")


def real_guide(inp: GuideInput, run_dir: Path) -> GuideResult:
    """Run the guide with the local claude CLI. Without the CLI the step is skipped, with the reason."""
    if shutil.which("claude") is None:
        return _result(inp, "skipped", "chưa cài claude CLI, nên chưa viết hướng dẫn")
    model = ClaudeCli(model=DEFAULT_MODEL)
    return write_guide(inp, run_dir, model)


__all__ = [
    "JUDGEMENT_WORDS",
    "SCHEMA_VERSION",
    "is_judgement",
    "real_guide",
    "record_guide",
    "write_guide",
]
