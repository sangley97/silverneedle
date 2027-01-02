"""A fake check that can kill its own process at a chosen point, used by tests/test_resume.py.

Run as a child:  python -m tests.resume_world <folder> <kill point> [options]
The child runs run_check and ends with os._exit at the kill point, so no finally block and no cleanup runs,
as when the app is closed. No network and no claude CLI: the download, scanners and model are fakes."""

from __future__ import annotations

import json
import os
import shutil
import sys
import threading
import time
from pathlib import Path

from core.events import EventStore
from core.guide.brief import GuideResult
from core.harness.claude_cli import ModelReply
from core.harness.loop import Limits
from core.scanners.base import (KIND_EXPOSED_SECRET, KIND_OTHER, STATUS_OK, STATUS_TIMEOUT, Coverage, Finding,
                                ScanResult)
from core.workflow import check as check_mod
from core.workflow.check import RunRef
from core.workflow.fetch import SourceInfo

COMMIT = "0123456789abcdef0123456789abcdef01234567"
URL = "https://github.com/vi--du/tom-tat"
RUN = "run_k"
TRACE = "a" * 32
KILLED = 77
FAKE_KEY = "sk-" + "Z9" * 16


class World:
    def __init__(self, folder: Path, kill: str = "", *, locations: int = 3, secret: bool = False,
                 slow_scanner: str = "", max_turns: int = 0, blocked: bool = False) -> None:
        self.folder, self.kill, self.locations = Path(folder), kill, locations
        self.secret, self.slow_scanner, self.max_turns = secret, slow_scanner, max_turns
        self.blocked = blocked  # the download reports one file the antivirus refused; the file is not there
        self.runs = self.folder / "runs"
        self.fetched_urls: list[str] = []
        self.scan_timeouts: list[float] = []
        self.budgets: list = []

    def store(self) -> EventStore:
        return EventStore(self.folder / "events.sqlite3")

    def die(self, point: str) -> None:
        if self.kill == point:
            os._exit(KILLED)

    # --- fakes -------------------------------------------------------------------------------------------

    def fetch(self, url: str, dest: Path) -> SourceInfo:
        self.fetched_urls.append(url)
        dest.mkdir(parents=True, exist_ok=True)
        (dest / "SKILL.md").write_text("".join(f"dòng {n}\n" for n in range(1, 9)), encoding="utf-8")
        if self.secret:
            (dest / "KEY.md").write_text(f"key = {FAKE_KEY}\n", encoding="utf-8")
        self.die("fetch")
        return SourceInfo(commit=COMMIT, files=2, total_bytes=10, blocked=("gone.md",) if self.blocked else ())

    def scanners(self) -> list:
        world = self

        class Lines:
            name = "skillspector"

            def run(self, target, timeout, cancelled=None):
                world.scan_timeouts.append(timeout)
                if world.slow_scanner:
                    if world.slow_scanner == "twice" or (world.kill and len(world.scan_timeouts) == 1):
                        return ScanResult(scanner=self.name, status=STATUS_TIMEOUT, version="1", coverage=Coverage())
                    world.die("scan-rerun")
                found = [Finding(self.name, "EA2", "MEDIUM", KIND_OTHER, "reads the environment", "SKILL.md", n)
                         for n in range(1, world.locations + 1)]
                return ScanResult(scanner=self.name, status=STATUS_OK, version="1", findings=found,
                                  coverage=Coverage(scanned=["SKILL.md"], complete=True))

        class Second:
            name = "gitleaks"

            def run(self, target, timeout, cancelled=None):
                world.die("scan")
                found = [Finding(self.name, "key", "HIGH", KIND_EXPOSED_SECRET, "có khoá", "KEY.md", 1)] \
                    if world.secret else []
                return ScanResult(scanner=self.name, status=STATUS_OK, version="1", findings=found,
                                  coverage=Coverage(scanned=["KEY.md"], complete=True))

        return [Lines(), Second()]

    def investigator(self, warning, source, trace, observer):
        self.budgets.append(observer.budget)
        worker = int(observer.actor.rsplit(":", 1)[1])
        model = Model(self, worker, warning, observer)
        return check_mod.run_investigation(warning, source, trace, observer, model)

    def trust(self, *args):
        self.die("trust")
        raise RuntimeError("no trust in this test")

    def guide(self, inp, guide_dir, observer=None):
        self.die("guide")
        return GuideResult(schema_version=1, rules_version=1, status="skipped", reason="test", commit=inp.commit,
                           kind=inp.kind, scope=inp.scope)

    # --- running -----------------------------------------------------------------------------------------

    def calls(self) -> list[dict]:
        path = self.folder / "calls.jsonl"
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []

    def run(self, store: EventStore, ref: RunRef) -> None:
        before = check_mod.INVESTIGATION_LIMITS
        if self.max_turns:
            check_mod.INVESTIGATION_LIMITS = Limits(max_turns=self.max_turns, max_seconds=600.0)
        try:
            check_mod.run_check(store, ref, runs_dir=self.runs, fetch=self.fetch, scanners=self.scanners(),
                                investigator=self.investigator, guide=self.guide, trust=self.trust,
                                summarizer=lambda *a: None, slots=threading.BoundedSemaphore(1))
        finally:
            check_mod.INVESTIGATION_LIMITS = before

    def start(self) -> None:
        store = self.store()
        if not store.run_events(RUN):
            store.append(run_id=RUN, type="run.created", actor="user",
                         data={"source_url": URL, "commit": None, "kind": "skill"}, trace_id=TRACE,
                         span_id="0123456789abcdef")
        self.run(store, RunRef(run_id=RUN, trace_id=TRACE, source_url=URL, kind="skill"))


class Model:
    """Each worker reads SKILL.md, then reports its line as HIGH once it sees the file."""

    model = "claude-test"

    def __init__(self, world: World, worker: int, warning, observer) -> None:
        self.world, self.worker, self.warning, self.observer = world, worker, warning, observer

    def provenance(self):
        return {"model_requested": self.model}

    def ask(self, prompt, system, timeout):
        seen = "dòng 8" in prompt
        with (self.world.folder / "calls.jsonl").open("a", encoding="utf-8") as fh:
            fh.write(json.dumps({"worker": self.worker, "saw_file": seen, "secret_in_prompt": FAKE_KEY in prompt,
                                 "max_turns": self.observer.limits.max_turns}) + "\n")
        if seen:
            self._kill_here()
            reply = {"action": "report", "summary": "đã đọc", "findings": [
                {"file": "SKILL.md", "line": self.warning.line, "quote": f"dòng {self.warning.line}",
                 "severity": "HIGH", "message": "đã đọc dòng này"}]} if self.warning.file == "SKILL.md" else \
                {"action": "report", "summary": "đã đọc", "findings": []}
        else:
            reply = {"action": "read_file", "path": "SKILL.md"}
        return ModelReply(json.dumps(reply, ensure_ascii=False), "end_turn", 10, 0, 0.0, 0.01, [self.model])

    def _kill_here(self) -> None:
        """"worker": worker 2 closes the app in its second call, after worker 1 ended and worker 3 saved a turn.
        "rerun": a single worker closes the app in the second call of its rerun."""
        if self.world.kill == "rerun" and self.observer.limits.max_turns == self.world.max_turns * 2:
            os._exit(KILLED)
        if self.world.kill != "worker":
            return
        if self.worker == 3:
            time.sleep(60)  # still in its call when the process ends
        if self.worker == 2:
            state = self.world.runs / RUN / "state.json"
            deadline = time.monotonic() + 20
            while time.monotonic() < deadline:
                try:
                    workers = json.loads(state.read_text(encoding="utf-8"))["workers"]
                except (OSError, ValueError):
                    workers = {}
                if "outcome" in workers.get("1", {}) and "snapshot" in workers.get("3", {}):
                    os._exit(KILLED)
                time.sleep(0.02)


def options(argv: list[str]) -> dict:
    return json.loads(argv[0]) if argv else {}


if __name__ == "__main__":
    if os.environ.get("SN_TEST_OFFLINE") != "1":
        sys.exit("only tests run this")
    World(Path(sys.argv[1]), sys.argv[2], **options(sys.argv[3:])).start()
