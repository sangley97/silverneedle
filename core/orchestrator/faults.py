"""Deliberate faults, for a real run that shows the retry and budget paths working.

Every fault here is chosen on purpose by the person who starts the run (the --inject-* flags of
core.orchestrator.run). Each one is logged as fault.injected with the note that it is not a real
error. Nothing is injected by default.

- FaultModel: the first N model calls of a worker raise a transient ModelError.
- FaultTools: the first N tool calls of a worker raise OSError, a transient read failure.
- FaultScanner: the SkillSpector step returns a timeout or an error instead of its findings.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from typing import Any

from core.harness.claude_cli import ModelError
from core.scanners.base import Coverage, ScanResult

NOTE = "deliberate fault, not a real error"
LogSink = Callable[[dict[str, Any]], None]


class FaultModel:
    def __init__(self, inner: Any, fail_first: int, worker: int, log: LogSink | None) -> None:
        self._inner = inner
        self._fail_first = fail_first
        self._worker = worker
        self._log = log
        self._calls = 0
        self._lock = threading.Lock()

    def ask(self, prompt: str, system: str, timeout: float):
        with self._lock:
            self._calls += 1
            call = self._calls
        if call <= self._fail_first:
            _emit(self._log, {"event": "fault.injected", "worker": self._worker, "kind": "model_transient",
                              "call": call, "note": NOTE})
            raise ModelError("injected transient model fault", transient=True)
        return self._inner.ask(prompt, system, timeout)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)


class FaultTools:
    def __init__(self, inner: Any, fail_first: int, worker: int, log: LogSink | None) -> None:
        self._inner = inner
        self._fail_first = fail_first
        self._worker = worker
        self._log = log
        self._calls = 0
        self._lock = threading.Lock()

    def _maybe_fail(self, tool: str) -> None:
        with self._lock:
            self._calls += 1
            call = self._calls
        if call <= self._fail_first:
            _emit(self._log, {"event": "fault.injected", "worker": self._worker, "kind": "tool_transient",
                              "tool": tool, "call": call, "note": NOTE})
            raise OSError("injected read failure")

    def list_files(self, path: str = "."):
        self._maybe_fail("list_files")
        return self._inner.list_files(path)

    def read_file(self, path: str, start_line: int = 1):
        self._maybe_fail("read_file")
        return self._inner.read_file(path, start_line)

    def grep(self, text: str, path: str = "."):
        self._maybe_fail("grep")
        return self._inner.grep(text, path)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)


class FaultScanner:
    """Stands in for the SkillSpector step. It returns a timeout or an error and no findings."""

    name = "skillspector"

    def __init__(self, status: str, log: LogSink | None) -> None:
        self.status = status
        self._log = log

    def run(self, target, timeout: float, cancelled=None) -> ScanResult:
        _emit(self._log, {"event": "fault.injected", "kind": "scanner", "status": self.status, "note": NOTE})
        return ScanResult(scanner=self.name, status=self.status, error=f"injected {self.status} ({NOTE})",
                          coverage=Coverage(complete=False))

    def version(self) -> str | None:
        return "injected"


def _emit(log: LogSink | None, event: dict[str, Any]) -> None:
    if log is not None:
        log(event)


class FaultDraft:
    """Deliberate: the first summary draft has its first claim moved to a line that is not a finding.

    Only the first reply is changed. The review loop should catch the claim and ask again."""

    def __init__(self, inner: Any, log: LogSink | None) -> None:
        self._inner = inner
        self._log = log
        self._done = False
        self._lock = threading.Lock()

    def ask(self, prompt: str, system: str, timeout: float):
        reply = self._inner.ask(prompt, system, timeout)
        with self._lock:
            if self._done:
                return reply
            self._done = True
        import json
        from dataclasses import replace

        try:
            data = json.loads(reply.text)
            data["claims"][0]["line"] = int(data["claims"][0]["line"]) + 100
        except (ValueError, KeyError, IndexError, TypeError):
            return reply
        _emit(self._log, {"event": "fault.injected", "kind": "draft_invented_location", "note": NOTE})
        return replace(reply, text=json.dumps(data, ensure_ascii=False))

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)
