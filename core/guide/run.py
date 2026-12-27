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
import re
import secrets
import shutil
import time
import unicodedata
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Protocol

from core.guide.brief import Brief, GuideResult, GuideInput
from core.guide.loop import AgentOutcome, run_agent
from core.guide.schema import (
    DRAFT_EXAMPLE,
    REVIEW_EXAMPLE,
    SECTIONS,
    Draft,
    Point,
    Review,
    parse_draft_lenient,
    parse_draft_reply,
    parse_review_reply,
)
from core.harness.actions import FormatError
from core.harness.agent import AGENT_DIR, load_agent_prompt
from core.harness.claude_cli import DEFAULT_MODEL, ClaudeCli
from core.harness.loop import Limits, ModelCaller, StopReason
from core.harness.tools import ReadOnlyTools, ToolError

WRITER_FILE = "guide-writer.md"
WRITER_GOAL = ("Write a beginner guide in Vietnamese for this {kind}, using only the files in the target folder. "
               "Sections: what, when, start, features, cautions. Use unknown for anything the files do not say.")
WRITER_INPUT = ("the target folder, read through read_file, grep and list_files; the brief carries kind, commit "
                "and scope only, never file content")
WRITER_OUTPUT_FORMAT = ('one JSON object: action "report" with summary, points (section, text, citations) and unknown; '
                        'each citation is an object with exactly the keys file, line, quote, and section and text belong '
                        'to the point, never to a citation; a second source for one point is a second citation in '
                        "that point's citations, and a second point is a new object in points, never inside "
                        'citations; or one tool action (list_files, read_file, grep)')
REVIEWER_GOAL = "Mark each drafted point supported or not by its cited lines."
REVIEWER_INPUT = ("numbered draft points with their cited file, line and quote, sent inside draft tags; the target "
                  "folder through read_file, grep and list_files")
REVIEWER_OUTPUT_FORMAT = ('one JSON object: action "report" with summary and verdicts (index, supported, reason); '
                          'or one tool action (list_files, read_file, grep)')
WRITER_DONE_WHEN = "a report whose citations pass the gate in code, or a limit is reached"
REVIEWER_DONE_WHEN = "one verdict for every point number, or a limit is reached"
# One read_file chunk for the guide's agents. The loop's observation limit (guide/loop.py) is larger.
GUIDE_READ_CHARS = 15_000
WRITER_FAILED = "Chưa viết được hướng dẫn cho lượt này. Nhãn không bị ảnh hưởng."
REVIEWER_FAILED = "Chưa soát lại được hướng dẫn cho lượt này. Nhãn không bị ảnh hưởng."
REVIEWER_FILE = "reviewer.md"
# Two corrections after a rejected reply, not one: the first correction often only fixes one key.
WRITER_LIMITS = Limits(max_turns=12, max_seconds=300.0, max_tokens=300_000, max_format_retries=2)
REVIEWER_LIMITS = Limits(max_turns=8, max_seconds=240.0, max_tokens=200_000, max_format_retries=2)

# Words that judge the project: they are removed from the guide, because the label decides safety.
# Matching ignores case and accents, so "vô hại" and "vo hai" both match.
JUDGEMENT_WORDS = (
    "an toan", "khong co rui ro", "khong nguy hiem", "dang tin", "tin cay", "khong doc hai",
    "vo hai", "yen tam", "da duoc kiem dinh", "safe", "harmless", "trusted",
)
# A single English word must match as a whole word: "safe" is a judgement, "safetensors" and "unsafe" are not.

SCHEMA_VERSION = 1
# Bump when the way a result is produced changes (the rules that decide what a reader sees).
# 3: replies that stay invalid keep their valid points; read_file reads in chunks with start_line.
# 4: the brief the agent reads is rendered from the Brief object (input, output shape, stop rule); the
#    citation error names the keys a citation may have.
# 5: read_file says when one line is cut at the chunk size, so the agents know the rest of the line is unread.
# 6: a draft with no "what" point is sent back once, so a guide always says what the project does when the files do.
RULES_VERSION = 6
MIN_QUOTE_CHARS = 8


def plain_text(text: str) -> str:
    """Lowercase, accents removed, đ mapped to d."""
    decomposed = unicodedata.normalize("NFKD", text.replace("đ", "d").replace("Đ", "D"))
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch)).lower()


def _judgement_pattern(word: str) -> re.Pattern[str]:
    plain = plain_text(word)
    if plain.isascii() and plain.replace(" ", "").isalpha() and " " not in plain:
        return re.compile(rf"\b{re.escape(plain)}\b")
    return re.compile(re.escape(plain))


_JUDGEMENT_PATTERNS = tuple(_judgement_pattern(word) for word in JUDGEMENT_WORDS)


def is_judgement(text: str) -> bool:
    plain = plain_text(text)
    return any(pattern.search(plain) for pattern in _JUDGEMENT_PATTERNS)


def point_problem(tools: ReadOnlyTools, point: Point) -> str | None:
    """The first citation of a point that does not match its file, or None when every citation matches."""
    for cite in point.citations:
        problem = _citation_problem(tools, cite.file, cite.line, cite.quote)
        if problem:
            return problem
    return None


def draft_gate(tools: ReadOnlyTools) -> Callable[[Any], str | None]:
    """A draft is accepted only when it has a "what" point and every citation names a real file, a real line
    and the quote on it. A draft without "what" is sent back once, with the reason, like any other rejection."""

    def gate(draft: Draft) -> str | None:
        if not any(point.section == "what" for point in draft.points):
            return ('no point in section "what"; add one point in "what" that says what the skill or repository does, '
                    "with a citation (for example its description, or its first heading or sentence)")
        for point in draft.points:
            problem = point_problem(tools, point)
            if problem:
                return problem
        return None

    return gate


def draft_salvage(tools: ReadOnlyTools) -> Callable[[str], tuple[Draft, list[str]] | None]:
    """After the retries: keep the points that pass the schema and the citation check, and report the rest.

    Returns None when no point is left, so the guide fails with its reason instead.
    """

    def salvage(raw: str) -> tuple[Draft, list[str]] | None:
        try:
            draft, dropped = parse_draft_lenient(raw)
        except FormatError:
            return None
        kept: list[Point] = []
        for point in draft.points:
            problem = point_problem(tools, point)
            if problem is None:
                kept.append(point)
            else:
                dropped.append(f"{point.section} point: {problem}")
        if not kept:
            return None
        return Draft(summary=draft.summary, points=tuple(kept), unknown=draft.unknown), dropped

    return salvage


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
    text = lines[line - 1].strip()
    # A quote must be long enough to find its line again. A line shorter than that must be quoted whole.
    if len(needle) < min(MIN_QUOTE_CHARS, len(text)):
        return f"the quote is too short: at least {min(MIN_QUOTE_CHARS, len(text))} characters, or the whole line"
    if needle and needle in lines[line - 1]:
        return None
    elsewhere = [n for n, text_ in enumerate(lines, start=1) if needle and needle in text_]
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


def reviewer_task(brief_text: str, points: list[Point]) -> str:
    lines = ["Check each numbered point against its cited lines in the target folder."]
    for number, point in enumerate(points, start=1):
        lines.append(f"{number}. [{point.section}] {point.text}")
        for cite in point.citations:
            lines.append(f"   cites {cite.file}:{cite.line} quote: {cite.quote}")
    return brief_text + "\n" + "<draft>\n" + _escape("\n".join(lines), "draft") + "\n</draft>"


def _escape(text: str, tag: str) -> str:
    return text.replace(f"</{tag}", f"<\\/{tag}")


class Hooks(Protocol):
    """Wraps the model and the tools of one agent. The workflow passes its observer, which records
    each call and checks the stop flag before it; tests and the default pass nothing."""

    def wrap_model(self, model: ModelCaller, actor: str) -> ModelCaller: ...

    def wrap_tools(self, tools: ReadOnlyTools, actor: str) -> ReadOnlyTools: ...


class _NoHooks:
    def wrap_model(self, model: ModelCaller, actor: str) -> ModelCaller:
        return model

    def wrap_tools(self, tools: ReadOnlyTools, actor: str) -> ReadOnlyTools:
        return tools


def write_guide(
    inp: GuideInput,
    run_dir: Path,
    model: ModelCaller,
    *,
    hooks: Hooks | None = None,
    writer_limits: Limits = WRITER_LIMITS,
    reviewer_limits: Limits = REVIEWER_LIMITS,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
    rng: random.Random | None = None,
) -> GuideResult:
    """Run writer, filter and reviewer. Never changes the label; returns what the page should show."""
    hooks = hooks or _NoHooks()
    writer = load_agent_prompt(AGENT_DIR / WRITER_FILE)
    reviewer = load_agent_prompt(AGENT_DIR / REVIEWER_FILE)
    run_dir.mkdir(parents=True, exist_ok=True)
    checked = ReadOnlyTools(inp.source, read_chars=GUIDE_READ_CHARS)
    # One trace_id per guide run: the run's own when the check workflow passed it, otherwise a new one.
    # Writer and reviewer rows share it.
    trace_id = inp.trace_id or secrets.token_hex(16)
    provenance = {"model_requested": DEFAULT_MODEL, "rules_version": RULES_VERSION, "trace_id": trace_id}

    writer_brief = Brief(
        agent=writer.name, goal=WRITER_GOAL.format(kind=inp.kind), kind=inp.kind, commit=inp.commit,
        scope=inp.scope, tools=writer.tools, input=WRITER_INPUT, output="guide-draft-v1",
        output_format=WRITER_OUTPUT_FORMAT, stop=_stop_rule(writer_limits, WRITER_DONE_WHEN),
    )
    _write_brief(run_dir / "brief-writer.json", writer_brief)
    draft_run = run_agent(
        "guide-writer", writer, hooks.wrap_tools(ReadOnlyTools(inp.source, read_chars=GUIDE_READ_CHARS), "agent:guide-writer"),
        hooks.wrap_model(model, "agent:guide-writer"), writer_brief.render(), parse_draft_reply,
        draft_gate(checked), writer_limits, example=DRAFT_EXAMPLE, salvage=draft_salvage(checked),
        clock=clock, sleep=sleep, rng=rng, trace_path=run_dir / "trace.jsonl", provenance=provenance,
    )
    agents = {"writer": _agent_row(draft_run)}
    if not draft_run.completed:
        return _result(inp, "failed", WRITER_FAILED, agents=agents)

    draft: Draft = draft_run.report
    checks: list[dict[str, Any]] = [{"name": "citations_checked", "passed": True,
                                     "detail": "mọi trích dẫn khớp file, dòng và có đủ độ dài"}]
    if draft_run.dropped:
        checks.append({"name": "points_dropped", "passed": False, "count": len(draft_run.dropped),
                       "detail": "; ".join(draft_run.dropped[:5])})
    points = [p for p in draft.points if not is_judgement(p.text)]
    unknown = [u for u in draft.unknown if not is_judgement(u)]
    removed_wording = len(draft.points) - len(points) + len(draft.unknown) - len(unknown)
    checks.append({"name": "judgement_wording_removed", "passed": True, "count": removed_wording})

    if not points:
        return _result(inp, "failed", "không có ý nào đủ căn cứ để đưa vào hướng dẫn", unknown=unknown,
                       checks=checks, agents=agents)

    reviewer_brief = Brief(
        agent=reviewer.name, goal=REVIEWER_GOAL, kind=inp.kind, commit=inp.commit, scope=inp.scope,
        tools=reviewer.tools, input=REVIEWER_INPUT, output="guide-review-v1",
        output_format=REVIEWER_OUTPUT_FORMAT, stop=_stop_rule(reviewer_limits, REVIEWER_DONE_WHEN),
    )
    _write_brief(run_dir / "brief-reviewer.json", reviewer_brief)
    review_run = run_agent(
        "reviewer", reviewer, hooks.wrap_tools(ReadOnlyTools(inp.source), "agent:reviewer"),
        hooks.wrap_model(model, "agent:reviewer"), reviewer_task(reviewer_brief.render(), list(points)),
        parse_review_reply,
        review_gate(len(points)), reviewer_limits, example=REVIEW_EXAMPLE,
        clock=clock, sleep=sleep, rng=rng, trace_path=run_dir / "trace.jsonl", provenance=provenance,
    )
    agents["reviewer"] = _agent_row(review_run)
    if not review_run.completed:
        return _result(inp, "failed", REVIEWER_FAILED, unknown=unknown, checks=checks, agents=agents)

    review: Review = review_run.report
    supported = {v.index for v in review.verdicts if v.supported}
    kept = [p for i, p in enumerate(points, start=1) if i in supported]
    checks.append({"name": "reviewer_checked", "passed": True, "count": len(points) - len(kept),
                   "detail": "số ý bị soát lại loại bỏ"})
    if not kept:
        return _result(inp, "failed", "soát lại không giữ lại ý nào", unknown=unknown, checks=checks, agents=agents)
    return _result(inp, "done", "hoàn tất", points=kept, unknown=unknown, checks=checks, agents=agents)


def _agent_row(outcome: AgentOutcome) -> dict[str, Any]:
    # The detail is the technical reason (for example an unexpected key). The reader sees only the reason
    # sentence; this row is for the trace and the result file.
    return {"agent": outcome.name, "stop_reason": outcome.stop_reason.value, "turns": outcome.turns,
            "detail": outcome.detail}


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
        rules_version=RULES_VERSION,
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


def _stop_rule(limits: Limits, done_when: str) -> dict[str, Any]:
    """The stop conditions the agent runs under: the rule for a finished report and every limit the loop enforces."""
    return {"done_when": done_when, **asdict(limits)}


def _write_brief(path: Path, brief: Brief) -> None:
    path.write_text(json.dumps(brief.to_dict(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def record_guide(run_dir: Path, result: GuideResult) -> None:
    """Write result.json. The API reads this file; the reason it holds is shown to the reader."""
    run_dir.mkdir(parents=True, exist_ok=True)
    tmp = run_dir / "result.json.tmp"
    tmp.write_text(json.dumps(result.to_dict(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(run_dir / "result.json")


def skipped_guide(inp: GuideInput, reason: str) -> GuideResult:
    return _result(inp, "skipped", reason)


def real_guide(inp: GuideInput, run_dir: Path, observer: Hooks | None = None) -> GuideResult:
    """Run the guide with the local claude CLI. Without the CLI the step is skipped, with the reason."""
    if shutil.which("claude") is None:
        return skipped_guide(inp, "chưa cài claude CLI, nên chưa viết hướng dẫn")
    model = ClaudeCli(model=DEFAULT_MODEL)
    return write_guide(inp, run_dir, model, hooks=observer)


__all__ = [
    "JUDGEMENT_WORDS",
    "RULES_VERSION",
    "SCHEMA_VERSION",
    "is_judgement",
    "real_guide",
    "record_guide",
    "write_guide",
]
