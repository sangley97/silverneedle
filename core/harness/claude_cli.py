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
from dataclasses import dataclass
from pathlib import Path


class ModelError(Exception):
    """The model call failed. `transient` tells the loop whether a retry may help."""

    def __init__(self, message: str, transient: bool = True) -> None:
        super().__init__(message)
        self.transient = transient


@dataclass(frozen=True)
class ModelReply:
    text: str
    stop_reason: str | None  # API stop_reason as reported in the claude -p JSON output
    input_tokens: int
    output_tokens: int
    cost_usd: float | None
    seconds: float


class ClaudeCli:
    def __init__(
        self,
        binary: str = "claude",
        model: str | None = None,
        workdir: Path | None = None,
        max_budget_usd: float | None = None,
    ) -> None:
        self.binary = binary
        self.model = model
        self.max_budget_usd = max_budget_usd
        # A neutral directory outside any git repository, so no project settings leak in.
        self.workdir = Path(workdir) if workdir else Path(tempfile.gettempdir()) / "silverneedle-claude-cwd"
        self.workdir.mkdir(parents=True, exist_ok=True)

    def ask(self, prompt: str, system: str, timeout: float) -> ModelReply:
        args = [
            self.binary,
            "-p",
            "--output-format",
            "json",
            "--tools",
            "",
            "--no-session-persistence",
            "--strict-mcp-config",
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
            raise ModelError(f"claude exited {proc.returncode}: {proc.stderr.strip()[:300]}")
        try:
            data = json.loads(proc.stdout)
        except ValueError as exc:
            raise ModelError("claude output was not JSON") from exc
        if not isinstance(data, dict) or data.get("is_error"):
            raise ModelError("claude reported an error")
        usage = data.get("usage") or {}
        input_tokens = sum(int(usage.get(k) or 0) for k in (
            "input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens"))
        output_tokens = int(usage.get("output_tokens") or 0)
        cost = data.get("total_cost_usd")
        return ModelReply(
            text=str(data.get("result") or ""),
            stop_reason=data.get("stop_reason"),
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cost_usd=float(cost) if isinstance(cost, (int, float)) else None,
            seconds=seconds,
        )
