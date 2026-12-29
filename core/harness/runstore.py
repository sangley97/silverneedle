"""Run folder: plan, step state and checkpoints, so a stopped check can continue.

    runs/<run_id>/            (gitignored)
      plan.json               steps with their done_when rules, agent and model, target digest, and the
                          replans made so far. Written at creation; a replan rewrites it atomically.
      state.json              status of each step and the agent snapshot. Written atomically after
                              each step and after each agent turn.
      scans/skillspector.json the scanner's result
      agent/result.json       the investigation's outcome, after the agent step
      agent/turn-NNN.json     one record per agent turn: the action, usage and stop reason
      report.json             the final label and its evidence
      run.log.jsonl          run log: one JSON line per event, same type names as core/events

Each step has a done_when rule (DONE_WHEN below). The rule is checked in code on the step's saved
output. A step whose output does not meet its rule has status "failed". If replan_change() knows an
alternative for that failure, apply_replan() changes the plan (one revision, recorded in plan.json)
and the step runs again. At most MAX_REPLANS_PER_STEP replans per step, counted in plan.json, so a
resume cannot reset the count.

A step that is done or failed with the same input_hash is skipped on resume and its saved output is read
back. A step that was running when the process stopped runs again from its start; for the agent
that means from the next turn, using the snapshot in state.json. Every tool is read-only, so a
repeated step does no harm. Nothing here starts a process or runs code from the target.
"""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
import time
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from core.scanners.base import Coverage, Finding, Gap, ScanResult
from core.verdict.verdict import Label

STATE_SCHEMA_VERSION = 1
STEP_NAMES = ("scan", "investigate", "verdict")
# Statuses after which a step is not run again unless its input_hash changes.
SETTLED_STATUSES = ("done", "failed")
MAX_REPLANS_PER_STEP = 1
# done_when: the step's saved output must have output[field] equal to one of the values in "in".
# A failed rule is a step failure; replan_change() decides whether the plan has an alternative.
DONE_WHEN: dict[str, dict[str, Any]] = {
    "scan": {"field": "status", "in": ["ok"]},
    "investigate": {"field": "status", "in": ["completed", "not_run"]},
    "verdict": {"field": "after", "in": [label.value for label in Label]},
}
# Factors the plan applies to the command-line limits. A replan doubles one of them.
ADJUST_KEYS = ("scan_timeout", "max_turns", "max_seconds")
SCAN_OUTPUT = "scans/skillspector.json"
AGENT_OUTPUT = "agent/result.json"
REPORT_OUTPUT = "report.json"
STATE_FILE = "state.json"
PLAN_FILE = "plan.json"
RUN_LOG_FILE = "run.log.jsonl"

# The plan fields that must match on resume. A different target, agent file, model, or scanner
# means the saved steps do not describe this check, so the caller must start a new run folder.
PLAN_MATCH_KEYS = ("target_digest", "agent_sha256", "model", "scanner")


class RunStoreError(Exception):
    """The run folder could not be written or read. The message says which file and why."""


# On Windows, os.replace fails with PermissionError while another program has the file open.
# The write is retried with short, growing waits (1.55 s in total); only PermissionError is retried.
REPLACE_WAITS = (0.05, 0.1, 0.2, 0.4, 0.8)
_sleep = time.sleep  # a module variable, so tests can replace it


class RunMismatch(Exception):
    """A resume was asked for a run folder whose plan differs from the current inputs."""


def target_digest(target: Path) -> str:
    """SHA-256 over the relative path, size, and content of every regular file under target.

    Files are read, never executed. Symbolic links and the .git folder are skipped, so the digest
    covers the same files the scanner and the read-only tools see.
    """
    root = Path(target).resolve()
    outer = hashlib.sha256()
    entries = []
    for path in root.rglob("*"):
        rel = path.relative_to(root)
        if ".git" in rel.parts or path.is_symlink() or not path.is_file():
            continue
        entries.append(rel.as_posix())
    for rel in sorted(entries):
        file_hash = hashlib.sha256()
        with (root / rel).open("rb") as fh:
            for chunk in iter(lambda: fh.read(1 << 16), b""):
                file_hash.update(chunk)
        outer.update(f"{rel}\0{file_hash.hexdigest()}\n".encode("utf-8"))
    return outer.hexdigest()


def stable_hash(value: Any) -> str:
    text = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def write_json_atomic(path: Path, data: Any) -> None:
    """Write to a temporary file, flush it to disk, then replace the target in one step."""
    write_text_atomic(path, json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True))


def write_text_atomic(path: Path, text: str) -> None:
    """Write text to a temporary file with a unique name, flush it, then replace the target.

    The temporary name is unique per call, so two writers of one target never share a temporary file.
    The replace is retried on PermissionError; a temporary file left by a failure is removed.
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".", suffix=".tmp")
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        _retry_permission(lambda: os.replace(tmp, path), path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def read_json(path: Path) -> Any:
    return json.loads(read_text(path))


def read_text(path: Path) -> str:
    return _retry_permission(lambda: Path(path).read_text(encoding="utf-8"), path)


def _retry_permission(action, path: Path):
    """Run action; on PermissionError wait a little and try again, then raise RunStoreError."""
    for wait in (*REPLACE_WAITS, None):
        try:
            return action()
        except PermissionError as exc:
            if wait is None:
                raise RunStoreError(
                    f"{path.name} is locked by another program (PermissionError after "
                    f"{len(REPLACE_WAITS)} retries); the saved state is unchanged"
                ) from exc
            _sleep(wait)


def scan_to_dict(scan: ScanResult) -> dict[str, Any]:
    return asdict(scan)


def scan_from_dict(data: dict[str, Any]) -> ScanResult:
    cov = data.get("coverage") or {}
    coverage = Coverage(
        scanned=list(cov.get("scanned", [])),
        gaps=[Gap(**gap) for gap in cov.get("gaps", [])],
        complete=bool(cov.get("complete", False)),
    )
    fields = {k: v for k, v in data.items() if k not in ("findings", "coverage")}
    return ScanResult(
        **fields,
        findings=[Finding(**f) for f in data.get("findings", [])],
        coverage=coverage,
    )


class RunDir:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)

    @property
    def plan_path(self) -> Path:
        return self.path / PLAN_FILE

    @property
    def state_path(self) -> Path:
        return self.path / STATE_FILE

    @property
    def log_path(self) -> Path:
        return self.path / RUN_LOG_FILE

    def exists(self) -> bool:
        return self.plan_path.is_file()

    def create(self, plan: dict[str, Any], state: dict[str, Any]) -> None:
        # State first, plan last: the plan is what exists() looks for, so a folder that
        # was cut off during creation is treated as new, not as a broken run.
        self.path.mkdir(parents=True, exist_ok=True)
        write_json_atomic(self.state_path, state)
        write_json_atomic(self.plan_path, plan)

    def load_plan(self) -> dict[str, Any]:
        return read_json(self.plan_path)

    def load_state(self) -> dict[str, Any]:
        return read_json(self.state_path)

    def save_state(self, state: dict[str, Any]) -> None:
        write_json_atomic(self.state_path, state)

    def write_output(self, rel: str, data: Any) -> None:
        write_json_atomic(self.path / rel, data)

    def read_output(self, rel: str) -> Any:
        return read_json(self.path / rel)

    def append_log(self, seq: int, event_type: str, data: dict[str, Any]) -> None:
        line = {"seq": seq, "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "type": event_type, "data": data}
        with self.log_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(line, ensure_ascii=False) + "\n")
            fh.flush()
            os.fsync(fh.fileno())

    def retire_turns(self, tag: str) -> None:
        """Move the turn files of a run that was replanned into agent/<tag>/, so the new run starts clean."""
        turns = sorted((self.path / "agent").glob("turn-*.json"))
        if not turns:
            return
        target = self.path / "agent" / tag
        target.mkdir(parents=True, exist_ok=True)
        for path in turns:
            os.replace(path, target / path.name)

    def write_turn(self, turn: int, record: dict[str, Any]) -> str:
        rel = f"agent/turn-{turn:03d}.json"
        write_json_atomic(self.path / rel, record)
        return rel


def check_done_when(rule: dict[str, Any], output: Any) -> str | None:
    """None when the output meets the rule; otherwise the reason, for the log and the state."""
    if not isinstance(output, dict):
        return "output is not an object"
    field = rule["field"]
    value = output.get(field)
    if value not in rule["in"]:
        return f"{field} is {value!r}, expected one of {', '.join(map(str, rule['in']))}"
    return None


def fresh_plan_fields() -> dict[str, Any]:
    """The plan fields that replans change. Revision 1 is the plan as first written."""
    return {
        "revision": 1,
        "adjust": {key: 1.0 for key in ADJUST_KEYS},
        "replans": [],  # one entry per applied replan: revision, step, reason, adjust key, new factor
    }


def replan_change(step: str, output: Any, plan: dict[str, Any]) -> dict[str, Any] | None:
    """The alternative for a failed step, or None when the plan has none or the step's replans are spent.

    Only failures with a known cause are replanned. A scan that timed out is run again with a longer
    timeout. An investigation that ran out of turns or time is run again from its first turn with a
    larger limit; the saved snapshot is not used, since it already holds the spent counters.
    Other failures (a scanner error, a refusal, repeated actions) would most likely repeat, so they
    are not replanned.
    """
    if sum(1 for r in plan.get("replans", []) if r["step"] == step) >= MAX_REPLANS_PER_STEP:
        return None
    if step == "scan" and output.get("status") == "timeout":
        return {"adjust": "scan_timeout", "reason": "scan timed out", "fresh": False}
    if step == "investigate" and output.get("status") == "partial":
        stop = output.get("stop_reason")
        if stop == "max_turns":
            return {"adjust": "max_turns", "reason": "turn limit reached", "fresh": True}
        if stop == "time_limit":
            return {"adjust": "max_seconds", "reason": "time limit reached", "fresh": True}
    return None


def apply_replan(plan: dict[str, Any], step: str, change: dict[str, Any]) -> None:
    """Record the replan in the plan dict: double one factor and add one entry. The caller writes the file."""
    key = change["adjust"]
    plan["adjust"][key] = plan["adjust"][key] * 2
    plan["revision"] += 1
    plan["replans"].append({
        "revision": plan["revision"], "step": step, "reason": change["reason"],
        "adjust": key, "factor": plan["adjust"][key],
    })


def fresh_state(run_id: str, trace_id: str) -> dict[str, Any]:
    return {
        "schema_version": STATE_SCHEMA_VERSION,
        "run_id": run_id,
        "trace_id": trace_id,
        "status": "running",
        "steps": {name: {"status": "pending", "input_hash": None, "output": None} for name in STEP_NAMES},
        "agent": None,  # the investigate snapshot, set while the agent step runs
    }


def check_plan(plan: dict[str, Any], expected: dict[str, Any]) -> None:
    """Raise RunMismatch naming each key whose saved value differs from the current one."""
    differing = [key for key in PLAN_MATCH_KEYS if plan.get(key) != expected.get(key)]
    if differing:
        names = ", ".join(differing)
        raise RunMismatch(
            f"the run folder was made for different inputs ({names}); start a new run folder"
        )
