"""Event types written to the run log.

Each event type has one Pydantic model. Writing an event whose data does not
match its model raises at write time, so a bad event never reaches SQLite.

The log never stores file contents, full prompts or secrets. Summaries are
capped at SUMMARY_MAX chars and carry paths and counts, not bodies.
"""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

SCHEMA_VERSION = 1
SUMMARY_MAX = 200

Summary = Field(max_length=SUMMARY_MAX)


class _Data(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class RunCreated(_Data):
    source_url: str = Summary
    commit: str | None = Field(default=None, max_length=64)
    kind: Literal["skill", "plugin", "repo"]


class RunResumed(_Data):
    from_step: str = Field(max_length=64)
    from_turn: int | None = Field(default=None, ge=0)


class RunFinished(_Data):
    status: Literal["done", "failed", "stopped"]
    reason: str = Summary


class StepStarted(_Data):
    step: str = Field(max_length=64)


class StepFinished(_Data):
    step: str = Field(max_length=64)
    status: Literal["done", "failed", "skipped"]
    duration_ms: int = Field(ge=0)


class HandoffRequested(_Data):
    """The agent stopped before it finished, so a person must look at what it did not reach.
    The label is not changed by this event; decide() already keeps it at least INSUFFICIENT."""

    to: Literal["human"]
    reason: str = Summary


class SourceFetched(_Data):
    # The exact commit that was downloaded and scanned, and how much of it.
    commit: str = Field(min_length=7, max_length=64)
    files: int = Field(ge=0)
    total_bytes: int = Field(ge=0)
    # Folders that hold a SKILL.md, relative to the repo root ("." is the root). Shown on the result
    # page so each skill can be checked on its own. Empty for a folder link.
    skills: list[str] = Field(default_factory=list, max_length=100)
    # How many SKILL.md folders the repo has; `skills` keeps only the first 100 of them.
    skills_total: int = Field(default=0, ge=0)


class ScannerFinished(_Data):
    scanner: str = Field(max_length=64)
    version: str = Field(max_length=64)
    status: Literal["ok", "error", "timeout"]
    duration_ms: int = Field(ge=0)
    scanned_count: int = Field(ge=0)
    gaps: list[Annotated[str, Field(max_length=SUMMARY_MAX)]] = Field(
        default_factory=list, max_length=200
    )


class FindingAdded(_Data):
    scanner: str = Field(max_length=64)
    rule_id: str = Field(max_length=128)
    severity: Literal["LOW", "MEDIUM", "HIGH", "CRITICAL", "UNKNOWN"]
    kind: str = Field(max_length=64)
    tier: Literal["block", "review", "note"]
    file: str | None = Field(default=None, max_length=SUMMARY_MAX)
    line: int | None = Field(default=None, ge=1)
    # Only for a note: one Vietnamese sentence saying what it is and why it does not change the label.
    note: str | None = Field(default=None, max_length=SUMMARY_MAX)


class FindingRaised(_Data):
    """The agent raised an existing finding, or the new severity changed its tier. Replaces the old view."""

    scanner: str = Field(max_length=64)
    rule_id: str = Field(max_length=128)
    file: str | None = Field(default=None, max_length=SUMMARY_MAX)
    line: int | None = Field(default=None, ge=1)
    from_severity: Literal["LOW", "MEDIUM", "HIGH", "CRITICAL", "UNKNOWN"]
    to_severity: Literal["LOW", "MEDIUM", "HIGH", "CRITICAL", "UNKNOWN"]
    from_tier: Literal["block", "review", "note"]
    to_tier: Literal["block", "review", "note"]
    reason: str = Summary


class ModelCalled(_Data):
    model: str = Field(max_length=128)
    input_tokens: int = Field(ge=0)
    cache_read_tokens: int = Field(ge=0)
    cache_write_tokens: int = Field(ge=0)
    output_tokens: int = Field(ge=0)
    duration_ms: int = Field(ge=0)
    attempt: int = Field(ge=1)
    # What the claude CLI reported for this call (total_cost_usd). None when the CLI did not report one,
    # for example for an older event or a call that the CLI answered without a cost.
    cost_usd: float | None = Field(default=None, ge=0)


class AgentFinished(_Data):
    agent: str = Field(max_length=64)
    # Must match core/harness/loop.py StopReason. tests/test_events.py compares them.
    stop_reason: Literal[
        "completed",
        "max_turns",
        "repeated_action",
        "time_limit",
        "token_limit",
        "no_progress",
        "model_failed",
        "format_failed",
        "output_truncated",
        "tool_errors",
        "paused_too_long",
        "budget_exhausted",
        "refused",
    ]
    turns: int = Field(ge=0)


class ToolFinished(_Data):
    tool: str = Field(max_length=64)
    args_summary: str = Summary
    status: Literal["ok", "error"]
    duration_ms: int = Field(ge=0)


class ToolBlocked(_Data):
    tool: str = Field(max_length=64)
    args_summary: str = Summary
    rule: str = Field(max_length=128)


class ApprovalRequested(_Data):
    approval_id: str = Field(max_length=64)
    action: str = Field(max_length=64)
    reason: str = Summary


class ApprovalResolved(_Data):
    approval_id: str = Field(max_length=64)
    action: str = Field(max_length=64)
    reason: str = Summary
    decision: Literal["approve", "deny"]


class CheckpointSaved(_Data):
    step: str = Field(max_length=64)
    turn: int | None = Field(default=None, ge=0)
    path: str = Field(max_length=SUMMARY_MAX)


# Each list line is a short summary; at most 200 lines per list (see SUMMARY_MAX).
SummaryLines = Annotated[list[Annotated[str, Field(max_length=SUMMARY_MAX)]], Field(max_length=200)]


class VerdictDecided(_Data):
    label: str = Field(max_length=64)
    scanned: SummaryLines
    not_scanned: SummaryLines
    errors: SummaryLines


# Registry: event type -> data model. The store refuses any type not listed here.
EVENT_MODELS: dict[str, type[_Data]] = {
    "run.created": RunCreated,
    "run.resumed": RunResumed,
    "run.finished": RunFinished,
    "step.started": StepStarted,
    "step.finished": StepFinished,
    "handoff.requested": HandoffRequested,
    "source.fetched": SourceFetched,
    "scanner.finished": ScannerFinished,
    "finding.added": FindingAdded,
    "finding.raised": FindingRaised,
    "model.called": ModelCalled,
    "agent.finished": AgentFinished,
    "tool.finished": ToolFinished,
    "tool.blocked": ToolBlocked,
    "approval.requested": ApprovalRequested,
    "approval.resolved": ApprovalResolved,
    "checkpoint.saved": CheckpointSaved,
    "verdict.decided": VerdictDecided,
}

EVENT_TYPES = tuple(EVENT_MODELS)

__all__ = ["EVENT_MODELS", "EVENT_TYPES", "SCHEMA_VERSION", "SUMMARY_MAX"]
