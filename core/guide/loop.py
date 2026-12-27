"""One bounded agent run for the guide: the writer or the reviewer.

It follows the same rules as the investigation loop (core/harness/loop.py): one model call per
turn, every stop reason decided in code, tools checked in code before they run, retries and
time charged to one clock, and a JSON trace written at the end. The differences are the reply
schema (core/guide/schema.py) and the gate that checks a finished report against the files.

The prompt is the agent's definition file, unchanged. The task text and the tool output are
sent as data inside tags. Nothing in them is treated as an instruction by this module.
"""

from __future__ import annotations

import json
import random
import time
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from core.harness.actions import ACTION_GREP, ACTION_LIST, ACTION_READ, FormatError, Action
from core.harness.agent import AgentPrompt
from core.harness.loop import (
    REPEAT_READ_NOTE,
    Limits,
    Mode,
    ModelCaller,
    ModelGaveUp,
    PermissionDenied,
    StopReason,
    TimeUp,
    call_with_retry,
    check_permission,
)
from core.harness.tools import ReadOnlyTools, ToolError

MAX_PROMPT_CHARS = 120_000
# One read_file chunk is at most 15,000 characters (see run.py), so a chunk and its note always fit here.
MAX_OBSERVATION_CHARS = 16_000
REJECTED_CUT_CHARS = 300
RAW_TRACE_CHARS = 4_000
MAX_TASK_CHARS = 20_000
_TOOL_TAG = "tool_output"

Parse = Callable[[str], tuple[str, Any]]  # returns ("tool", Action) or ("report", report); raises FormatError
Gate = Callable[[Any], str | None]  # returns the reason a report must be fixed, or None when it is accepted
# Called when format retries are used up and the last reply is complete JSON. Returns the report made of the
# parts that pass, and the reasons for each part that was left out; None when nothing is left to keep.
Salvage = Callable[[str], tuple[Any, list[str]] | None]


@dataclass
class AgentOutcome:
    name: str
    stop_reason: StopReason
    detail: str = ""
    report: Any = None
    turns: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    seconds: float = 0.0
    retries: int = 0
    trace: list[dict[str, Any]] = field(default_factory=list)
    dropped: list[str] = field(default_factory=list)  # parts of a salvaged report that were left out

    @property
    def completed(self) -> bool:
        return self.stop_reason is StopReason.COMPLETED


def run_agent(
    name: str,
    agent: AgentPrompt,
    tools: ReadOnlyTools,
    model: ModelCaller,
    task: str,
    parse: Parse,
    gate: Gate,
    limits: Limits,
    *,
    example: str | None = None,
    salvage: Salvage | None = None,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
    rng: random.Random | None = None,
    trace_path: Path | None = None,
    provenance: dict[str, Any] | None = None,
) -> AgentOutcome:
    granted = frozenset(agent.tools)
    started = clock()
    rng = rng or random.Random()
    history: list[tuple[str, str]] = []
    seen_calls: Counter[str] = Counter()
    seen_lines: set[str] = set()
    trace: list[dict[str, Any]] = []
    turns = in_tokens = out_tokens = retries = 0
    format_errors = tool_errors = no_progress = 0

    def finish(reason: StopReason, detail: str = "", report: Any = None, dropped: list[str] | None = None) -> AgentOutcome:
        outcome = AgentOutcome(
            name=name,
            stop_reason=reason,
            detail=detail,
            report=report,
            dropped=list(dropped or []),
            turns=turns,
            input_tokens=in_tokens,
            output_tokens=out_tokens,
            seconds=clock() - started,
            retries=retries,
            trace=trace,
        )
        if trace_path is not None:
            _write_trace(trace_path, outcome, provenance or {}, agent.provenance())
        return outcome

    while True:
        if turns >= limits.max_turns:
            return finish(StopReason.MAX_TURNS, f"{limits.max_turns} turns used without a finished report")
        if clock() - started >= limits.max_seconds:
            return finish(StopReason.TIME_LIMIT, f"time limit of {limits.max_seconds:.0f} s reached")
        if in_tokens + out_tokens >= limits.max_tokens:
            return finish(StopReason.TOKEN_LIMIT, f"token limit of {limits.max_tokens} reached")

        prompt = build_prompt(task, history, limits.max_turns - turns)
        try:
            reply, used = call_with_retry(model, prompt, agent.text, limits, clock, started, sleep, rng)
        except TimeUp:
            return finish(StopReason.TIME_LIMIT, f"time limit of {limits.max_seconds:.0f} s reached during a model call")
        except ModelGaveUp as exc:
            return finish(StopReason.MODEL_FAILED, str(exc))
        retries += used
        turns += 1
        in_tokens += reply.input_tokens
        out_tokens += reply.output_tokens
        sr = reply.stop_reason
        row: dict[str, Any] = {
            "turn": turns,
            "elapsed_s": round(clock() - started, 2),
            "stop_reason": sr,
            "input_tokens": reply.input_tokens,
            "output_tokens": reply.output_tokens,
            "model_used": reply.models_used,
            "retries": used,
        }

        if sr == "refusal":
            row["outcome"] = "refusal"
            trace.append(row)
            return finish(StopReason.REFUSED, "the model refused this request; not retried")

        problem: str | None = None
        cause = StopReason.FORMAT_FAILED
        parsed: tuple[str, Any] | None = None
        if sr == "max_tokens":
            problem = "reply was cut off at the output limit; the cut text was not used"
            cause = StopReason.OUTPUT_TRUNCATED
        elif sr == "tool_use":
            problem = "tool_use is not available here; tools are switched off, so nothing was run"
        elif sr not in ("end_turn", "stop_sequence"):
            problem = f"unexpected stop_reason: {sr}"
        else:
            try:
                parsed = parse(reply.text)
            except FormatError as exc:
                problem = str(exc)
            else:
                if parsed[0] == "report":
                    gate_problem = gate(parsed[1])
                    if gate_problem:
                        problem = f"report rejected: {gate_problem}"
                    else:
                        row["outcome"] = "report"
                        trace.append(row)
                        return finish(StopReason.COMPLETED, "", parsed[1])

        if problem is not None:
            format_errors += 1
            # The raw reply is kept in the trace (cut at RAW_TRACE_CHARS) so a rejection can be read as the model wrote it.
            row.update(outcome="rejected", detail=problem, reply=reply.text[:RAW_TRACE_CHARS])
            trace.append(row)
            if format_errors > limits.max_format_retries:
                if salvage is not None and sr in ("end_turn", "stop_sequence"):
                    kept = salvage(reply.text)
                    if kept is not None:
                        report, dropped = kept
                        trace[-1]["outcome"] = "salvaged"
                        return finish(StopReason.COMPLETED, "", report, dropped)
                return finish(cause, problem)
            # Send back the start of the rejected reply and one complete valid example, so the model
            # can copy the whole shape instead of repeating the same mistake.
            cut = reply.text.strip()[:REJECTED_CUT_CHARS]
            hint = f" One complete valid example: {example}" if example else ""
            history.append((
                "(reply rejected)",
                f"ERROR: {problem}. Your rejected reply began: {cut!r}. "
                f"Reply with exactly one complete JSON object that fits the schema, with all points in one report.{hint}",
            ))
            continue

        assert parsed is not None
        action: Action = parsed[1]
        asked = json.dumps({"action": action.name, **action.args}, ensure_ascii=False, sort_keys=True)
        row["asked"] = asked
        key = action.key()
        seen_calls[key] += 1
        if seen_calls[key] >= limits.max_identical:
            row["outcome"] = "repeated_action"
            trace.append(row)
            return finish(StopReason.REPEATED_ACTION, f"same call requested {seen_calls[key]} times: {asked}")
        if seen_calls[key] == 2 and action.name == ACTION_READ:
            # The text of this chunk is already in the history. Send a reminder, not the chunk again.
            row["outcome"] = "repeat_note"
            trace.append(row)
            history.append((asked, REPEAT_READ_NOTE))
            continue

        try:
            check_permission(Mode.EXECUTE, action.name, granted)
            result_text = _run_tool(tools, action)
        except (PermissionDenied, ToolError) as exc:
            tool_errors += 1
            no_progress += 1
            row.update(outcome="tool_error", detail=str(exc))
            trace.append(row)
            history.append((asked, f"ERROR: {exc}"))
            if tool_errors > limits.max_tool_errors:
                return finish(StopReason.TOOL_ERRORS, f"{tool_errors} tool refusals")
            if no_progress >= limits.max_no_progress:
                return finish(StopReason.NO_PROGRESS, f"{no_progress} turns in a row added nothing new")
            continue

        new_lines = {line for line in result_text.splitlines() if line and line not in seen_lines}
        seen_lines |= new_lines
        no_progress = 0 if new_lines else no_progress + 1
        row.update(outcome="ok", progress=bool(new_lines), result_chars=len(result_text))
        trace.append(row)
        history.append((asked, result_text))
        if no_progress >= limits.max_no_progress:
            return finish(StopReason.NO_PROGRESS, f"{no_progress} turns in a row added nothing new")


def _run_tool(tools: ReadOnlyTools, action: Action) -> str:
    if action.name == ACTION_LIST:
        return tools.list_files(action.args["path"])
    if action.name == ACTION_READ:
        return tools.read_file(action.args["path"], action.args["start_line"])
    if action.name == ACTION_GREP:
        return tools.grep(action.args["text"], action.args["path"])
    raise ToolError(f"unknown tool: {action.name}")


def build_prompt(task: str, history: list[tuple[str, str]], turns_left: int) -> str:
    header = [
        "<brief>",
        _escape(_clip(task, MAX_TASK_CHARS), "brief"),
        "</brief>",
        f"Turns left: {turns_left}.",
    ]
    steps = [
        f"Step {i}. You replied: {asked}\nResult:\n<{_TOOL_TAG}>\n{_escape(_clip(result, MAX_OBSERVATION_CHARS), _TOOL_TAG)}\n</{_TOOL_TAG}>"
        for i, (asked, result) in enumerate(history, start=1)
    ]
    omitted = 0
    while steps and len("\n".join(header + steps)) > MAX_PROMPT_CHARS:
        steps.pop(0)
        omitted += 1
    if omitted:
        header.append(f"[{omitted} earlier steps omitted to fit the context]")
    return "\n".join(header + steps + ["Reply with the next single JSON object."])


def _clip(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[:limit] + "\n[clipped]"


def _escape(text: str, tag: str) -> str:
    return text.replace(f"</{tag}", f"<\\/{tag}")


def _write_trace(path: Path, outcome: AgentOutcome, provenance: dict[str, Any], agent: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({
            "provenance": provenance,
            "agent": agent,  # file, name, model, granted tools and the SHA-256 of the definition file
            "stop_reason": outcome.stop_reason.value,
            "detail": outcome.detail,
            "turns": outcome.turns,
            "seconds": round(outcome.seconds, 2),
            "input_tokens": outcome.input_tokens,
            "output_tokens": outcome.output_tokens,
            "steps": outcome.trace,
        }, ensure_ascii=False) + "\n")
