"""Continue a check that was cut off because the app closed.

Two sources. The event log says what was already done and written: finished steps, reruns already used and
model replies already paid for. runs/<id>/state.json holds what the log does not: the scan results after quotes
of keys were removed, each worker's snapshot and result, and the agent file and model the run started with.
Snapshots are taken from the masked checkout only, so the file holds no key. It is deleted when the run ends.
"""

from __future__ import annotations

import threading
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import Any

from core.events import Event
from core.harness.actions import AgentFinding
from core.harness.agent import AgentPromptError, load_agent_prompt
from core.harness.claude_cli import DEFAULT_MODEL
from core.harness.loop import Investigation, Mode, StopReason, Warning
from core.harness.runstore import RunStoreError, read_json, scan_from_dict, scan_to_dict, write_json_atomic
from core.orchestrator.dispatch import WorkerRun
from core.scanners.base import ScanResult
from core.workflow.fetch import parse_github_url

STATE_FILE = "state.json"
STATE_VERSION = 1
STEP_ORDER = ("fetch", "scan", "investigate", "verdict", "trust", "guide")
# A fetch or a scan that failed has no result to read back, so it is done again.
NEEDS_SUCCESS = ("fetch", "scan")
INVESTIGATOR_ACTOR = "agent:investigator:"
BUDGET_ACTORS = (INVESTIGATOR_ACTOR, "agent:aggregator")


class StateUnusable(Exception):
    """There is no saved state this run can continue from. The message is shown to the reader."""


@dataclass
class History:
    """What the event log says was already done. Empty for a first run."""

    resumed: bool = False
    commit: str | None = None
    done: frozenset[str] = frozenset()
    trust_started: bool = False
    summary_published: bool = False
    scan_replans: frozenset[str] = frozenset()  # scanner names whose one rerun is used
    worker_replans: dict[int, str] = field(default_factory=dict)  # worker -> the limit that was doubled
    turns: int = 0  # model replies already charged to the shared budget
    tokens: int = 0
    usd: float | None = 0.0

    @classmethod
    def from_events(cls, events: list[Event]) -> "History":
        history = cls()
        done: set[str] = set()
        scanners: set[str] = set()
        for e in events:
            data = e.data
            if e.type == "run.resumed":
                history.resumed = True
            elif e.type == "source.fetched":
                history.commit = data["commit"]
            elif e.type == "step.started" and data["step"] == "trust":
                history.trust_started = True
            elif e.type == "step.finished" and (data["status"] == "done" or data["step"] not in NEEDS_SUCCESS):
                done.add(data["step"])
            elif e.type == "summary.published":
                history.summary_published = True
            elif e.type == "plan.replanned":
                if data["step"] == "scan":
                    scanners.add(data["scanner"])
                else:
                    history.worker_replans[data["worker"]] = data["limit"]
            elif e.type == "model.called" and e.actor.startswith(BUDGET_ACTORS):
                history.turns += 1
                history.tokens += sum(data[k] for k in
                                      ("input_tokens", "cache_read_tokens", "cache_write_tokens", "output_tokens"))
                cost = data.get("cost_usd")
                history.usd = None if cost is None or history.usd is None else history.usd + cost
        history.done = frozenset(done)
        history.scan_replans = frozenset(scanners)
        return history

    @property
    def from_step(self) -> str:
        return next((step for step in STEP_ORDER if step not in self.done), "finish")


def interrupted(events: list[Event]) -> bool:
    """True when the last thing that happened to the run is the app closing it at startup."""
    last = next((e for e in reversed(events) if e.type in ("run.finished", "run.resumed")), None)
    return last is not None and last.type == "run.finished" and last.actor == "system"


def current_events(events: list[Event]) -> list[Event]:
    """The events without the findings of a step that was later done again."""
    out: list[Event] = []
    for event in events:
        if event.type == "run.resumed":
            step = event.data["from_step"]
            if step in ("fetch", "scan"):
                out = [e for e in out if e.type not in ("finding.added", "finding.raised")]
            elif step == "investigate":
                out = [e for e in out if e.type != "finding.raised"
                       and not (e.type == "finding.added" and e.data["scanner"] == "agent")]
        out.append(event)
    return out


def pinned_url(source_url: str, commit: str) -> str:
    """The same link, naming the commit that was downloaded the first time."""
    link = parse_github_url(source_url)
    base = f"https://github.com/{link.owner}/{link.repo}/tree/{commit}"
    return f"{base}/{link.subdir}" if link.subdir else base


def _agent_identity() -> dict[str, str] | None:
    try:
        return {"sha256": load_agent_prompt().sha256, "model": DEFAULT_MODEL}
    except AgentPromptError:
        return None


class SavedState:
    """state.json of one run. Workers save from their own threads, so every write holds the lock."""

    def __init__(self, run_dir: Path, data: dict[str, Any]) -> None:
        self.path = run_dir / STATE_FILE
        self.data = data
        self._lock = threading.Lock()

    @classmethod
    def new(cls, run_dir: Path) -> "SavedState":
        state = cls(run_dir, {"version": STATE_VERSION, "agent": _agent_identity(), "commit": None,
                              "scan": None, "workers": {}})
        state._write()
        return state

    @classmethod
    def load(cls, run_dir: Path) -> "SavedState":
        """The saved state of a run that may continue. Raises StateUnusable otherwise."""
        try:
            data = read_json(run_dir / STATE_FILE)
        except (OSError, ValueError, RunStoreError) as exc:
            raise StateUnusable("lượt này không có trạng thái đã lưu, hãy quét lại") from exc
        if not isinstance(data, dict) or data.get("version") != STATE_VERSION or not isinstance(data.get("workers"), dict):
            raise StateUnusable("trạng thái đã lưu không đọc được, hãy quét lại")
        if data.get("agent") is None or data["agent"] != _agent_identity():
            raise StateUnusable("agent điều tra hoặc model đã đổi từ khi lượt bị ngắt, hãy quét lại")
        return cls(run_dir, data)

    def _write(self) -> None:
        write_json_atomic(self.path, self.data)

    def delete(self) -> None:
        self.path.unlink(missing_ok=True)

    def save_commit(self, commit: str) -> None:
        with self._lock:
            self.data["commit"] = commit
            self._write()

    def save_scan(self, results: list[ScanResult]) -> None:
        """Call only with results whose quotes of keys are already removed."""
        with self._lock:
            self.data["scan"] = [scan_to_dict(replace(r, command=[])) for r in results]
            self._write()

    def scan(self) -> list[ScanResult] | None:
        rows = self.data["scan"]
        return None if rows is None else [scan_from_dict(row) for row in rows]

    def _worker(self, index: int) -> dict[str, Any]:
        return self.data["workers"].setdefault(str(index), {})

    def save_snapshot(self, index: int, rerun: bool, snapshot: dict[str, Any]) -> None:
        with self._lock:
            self._worker(index).update(rerun=rerun, snapshot=snapshot)
            self._write()

    def snapshot(self, index: int, rerun: bool) -> dict[str, Any] | None:
        """The snapshot of this attempt. The first attempt's snapshot is never used for the rerun."""
        with self._lock:
            row = self.data["workers"].get(str(index), {})
            return row.get("snapshot") if row.get("rerun") == rerun else None

    def save_outcome(self, index: int, outcome: dict[str, Any]) -> None:
        with self._lock:
            self.data["workers"][str(index)] = {"outcome": outcome}
            self._write()

    def outcomes(self) -> dict[int, dict[str, Any]]:
        with self._lock:
            return {int(k): v["outcome"] for k, v in self.data["workers"].items() if "outcome" in v}


def investigation_outcome(inv: Investigation) -> dict[str, Any]:
    return {"investigation": {
        "stop_reason": inv.stop_reason.value, "summary": inv.summary, "turns": inv.turns,
        "input_tokens": inv.input_tokens, "output_tokens": inv.output_tokens, "seconds": inv.seconds,
        "agent_findings": [asdict(f) for f in inv.agent_findings],
    }}


def known_run(index: int, warning: Warning, outcome: dict[str, Any]) -> WorkerRun:
    """A worker that already ended, as the dispatcher would have returned it."""
    run = WorkerRun(index=index, warning=warning, error=outcome.get("error"), skipped=outcome.get("skipped"))
    saved = outcome.get("investigation")
    if saved is not None:
        run.investigation = Investigation(
            warning=warning, mode=Mode.EXECUTE, stop_reason=StopReason(saved["stop_reason"]),
            summary=saved["summary"], turns=saved["turns"], input_tokens=saved["input_tokens"],
            output_tokens=saved["output_tokens"], seconds=saved["seconds"],
            agent_findings=[AgentFinding(**f) for f in saved["agent_findings"]],
        )
    elif "not_run" in outcome:
        run.error = "RuntimeError"
    return run
