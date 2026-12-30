"""One model turn through the local `claude -p` command.

Each call is stateless: the loop sends the whole transcript every time. Built-in tools
are switched off with `--tools ""`, and MCP servers are skipped with --strict-mcp-config.
The prompt goes through stdin because a transcript can be longer than the Windows
command-line limit. ANTHROPIC_API_KEY is removed from the child environment, so the
call uses the existing Claude Code login and never an API key.
"""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path


# Pinned model. A run uses this unless a caller passes another model, and the trace records
# the model the CLI reports it used.
DEFAULT_MODEL = "claude-haiku-5-5"

# Settings isolation. Without these, claude -p loads the user's settings: their hooks
# (SessionStart and others), enabled plugins, and skills. Measured on this machine: the
# hooks added about 11.8k input tokens per call, and with these flags the same call used
# about 0.5k. --setting-sources "" loads no user, project, or local settings. --bare is not
# used, because it would also stop OAuth login, and this harness does not use an API key.
ISOLATION_ARGS = ["--setting-sources", "", "--disable-slash-commands", "--strict-mcp-config"]


# Failures that a retry cannot fix: the budget is spent, the login or key is missing or refused,
# or the model name is wrong. Matched on the text the CLI prints; anything else is transient
# and retried by the loop, up to its limit.
PERMANENT_MARKERS = (
    "budget",
    "not logged in",
    "login",
    "api key",
    "authentication",
    "unauthorized",
    "invalid model",
    "model not found",
    "unrecognized_model",
)


def is_permanent_failure(text: str) -> bool:
    lowered = text.lower()
    return any(marker in lowered for marker in PERMANENT_MARKERS)


# Kill switch. With SILVERNEEDLE_MODEL_OFF set to 1, true, yes or on, no model call starts: every
# call through ClaudeCli.ask fails at once, as a permanent error. The scan still runs and its result
# stands; each step that needed a model records its own failure. Read on every call, so an
# operator can set it in the window that runs the API and restart it.
MODEL_OFF_ENV = "SILVERNEEDLE_MODEL_OFF"
_MODEL_OFF_VALUES = frozenset({"1", "true", "yes", "on"})


def model_calls_off() -> bool:
    return os.environ.get(MODEL_OFF_ENV, "").strip().lower() in _MODEL_OFF_VALUES


class ModelError(Exception):
    """The model call failed. `transient` tells the loop whether a retry may help."""

    def __init__(self, message: str, transient: bool = True) -> None:
        super().__init__(message)
        self.transient = transient


@dataclass(frozen=True)
class ModelReply:
    text: str
    stop_reason: str | None  # API stop_reason as reported in the claude -p JSON output
    # input_tokens is the total: uncached plus cache reads and cache writes.
    input_tokens: int
    output_tokens: int
    cost_usd: float | None
    seconds: float
    models_used: list[str] = field(default_factory=list)
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0


class ClaudeCli:
    def __init__(
        self,
        binary: str = "claude",
        model: str | None = DEFAULT_MODEL,
        workdir: Path | None = None,
        max_budget_usd: float | None = None,
    ) -> None:
        self.binary = binary
        self.model = model
        self._cli_version: str | None = None
        self.max_budget_usd = max_budget_usd
        # A neutral directory outside any git repository, so no project settings leak in.
        self.workdir = Path(workdir) if workdir else Path(tempfile.gettempdir()) / "silverneedle-claude-cwd"
        self.workdir.mkdir(parents=True, exist_ok=True)

    def cli_version(self) -> str | None:
        """Version string printed by the claude binary, read once."""
        if self._cli_version is None:
            try:
                proc = subprocess.run([self.binary, "--version"], stdin=subprocess.DEVNULL, capture_output=True, text=True,
                                      encoding="utf-8", errors="replace", timeout=60, check=False)
                self._cli_version = proc.stdout.strip() or "unknown"
            except (OSError, subprocess.TimeoutExpired):
                self._cli_version = "unknown"
        return self._cli_version

    def provenance(self) -> dict:
        return {
            "model_requested": self.model,
            "cli_version": self.cli_version(),
            "isolation_args": ISOLATION_ARGS,
            "builtin_tools": "off (--tools \"\")",
            "api_key_passed": False,
        }

    def ask(self, prompt: str, system: str, timeout: float) -> ModelReply:
        if model_calls_off():
            raise ModelError(f"model calls are off ({MODEL_OFF_ENV})", transient=False)
        args = [
            self.binary,
            "-p",
            "--output-format",
            "json",
            "--tools",
            "",
            "--no-session-persistence",
            *ISOLATION_ARGS,
            "--system-prompt",
            system,
        ]
        if self.model:
            args += ["--model", self.model]
        if self.max_budget_usd is not None:
            args += ["--max-budget-usd", f"{self.max_budget_usd:.2f}"]
        env = {k: v for k, v in os.environ.items() if k != "ANTHROPIC_API_KEY"}
        started = time.monotonic()
        try:
            proc = subprocess.run(
                args,
                input=prompt,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=max(timeout, 1.0),
                cwd=str(self.workdir),
                env=env,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise ModelError(f"claude call timed out after {timeout:.0f} s") from exc
        except FileNotFoundError as exc:
            raise ModelError("claude command not found", transient=False) from exc
        seconds = time.monotonic() - started
        if proc.returncode != 0:
            raise ModelError(f"claude exited {proc.returncode}: {proc.stderr.strip()[:300]}",
                             transient=not is_permanent_failure(proc.stderr + "\n" + proc.stdout))
        try:
            data = json.loads(proc.stdout)
        except ValueError as exc:
            # The CLI can print a warning line before its JSON; a bad model name is one of them.
            raise ModelError("claude output was not JSON",
                             transient=not is_permanent_failure(proc.stdout + "\n" + proc.stderr)) from exc
        if not isinstance(data, dict):
            raise ModelError("claude output was not a JSON object")
        if data.get("is_error"):
            detail = f"{data.get('subtype', '')} {data.get('result', '')}"
            raise ModelError("claude reported an error", transient=not is_permanent_failure(detail))
        usage = data.get("usage") or {}
        cache_write = int(usage.get("cache_creation_input_tokens") or 0)
        cache_read = int(usage.get("cache_read_input_tokens") or 0)
        input_tokens = int(usage.get("input_tokens") or 0) + cache_write + cache_read
        output_tokens = int(usage.get("output_tokens") or 0)
        cost = data.get("total_cost_usd")
        return ModelReply(
            text=str(data.get("result") or ""),
            stop_reason=data.get("stop_reason"),
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cost_usd=float(cost) if isinstance(cost, (int, float)) else None,
            seconds=seconds,
            models_used=sorted((data.get("modelUsage") or {}).keys()),
            cache_read_tokens=cache_read,
            cache_write_tokens=cache_write,
        )
