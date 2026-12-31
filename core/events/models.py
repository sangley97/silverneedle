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


# source.trust: facts about where the repository comes from (core/trust). For reading only; never an input
# to the label or to an agent. A section that could not be read is "unavailable" with a reason.
Short = Annotated[str, Field(max_length=SUMMARY_MAX)]
Sentence = Annotated[str, Field(max_length=300)]


class _Section(_Data):
    reason: Short | None = None


class TrustRepo(_Section):
    status: Literal["ok", "unavailable"]
    full_name: Short | None = None
    moved_to: Short | None = None
    stars: int | None = Field(default=None, ge=0)
    forks: int | None = Field(default=None, ge=0)
    created_at: Short | None = None
    pushed_at: Short | None = None
    license: Short | None = None
    archived: bool | None = None
    parent: Short | None = None


class TrustOwner(_Section):
    status: Literal["ok", "unavailable"]
    login: Short | None = None
    type: Literal["organization", "user"] | None = None
    created_at: Short | None = None
    # Domain verified by GitHub. None for a user account, which cannot be verified.
    verified: bool | None = None


class TrustWeek(_Data):
    start: str = Field(max_length=10)
    count: int = Field(ge=0)


class TrustStars(_Section):
    status: Literal["ok", "too_few", "unavailable"]
    weeks: list[TrustWeek] = Field(default_factory=list, max_length=120)  # oldest first
    truncated: bool = False  # older weeks exist and are not shown
    peak_7d: int | None = Field(default=None, ge=0)


class TrustAdvisory(_Data):
    id: Short
    severity: Short | None = None
    published_at: Short | None = None
    url: Short | None = None


class TrustAdvisories(_Section):
    status: Literal["ok", "none", "unavailable"]
    items: list[TrustAdvisory] = Field(default_factory=list, max_length=5)
    more: bool = False


class TrustScorecard(_Section):
    status: Literal["ok", "none", "unavailable"]  # none: not graded
    score: float | None = None
    date: Short | None = None
    url: Sentence | None = None


class TrustCertificate(_Data):
    name: Short
    result: Literal["matches", "mismatch", "unverified", "parent"]
    detail: Short
    url: Short | None = None


class TrustCertificates(_Section):
    status: Literal["ok", "none", "unavailable"]
    items: list[TrustCertificate] = Field(default_factory=list, max_length=8)


class TrustSameName(_Section):
    status: Literal["flagged", "copy", "common", "none", "unavailable"]
    other: Short | None = None
    url: Sentence | None = None


class TrustFlag(_Data):
    code: Literal["stars_burst", "few_forks", "owner_lookalike", "same_name", "certificate_mismatch"]
    section: Literal["stars", "certificates", "same_name"]
    text: Sentence


class SourceTrust(_Data):
    repo: TrustRepo
    owner: TrustOwner
    stars: TrustStars
    advisories: TrustAdvisories
    scorecard: TrustScorecard
    certificates: TrustCertificates
    same_name: TrustSameName
    flags: list[TrustFlag] = Field(default_factory=list, max_length=8)
    fetched_at: Short  # the oldest answer used
    cached: bool = False


# Registry: event type -> data model. The store refuses any type not listed here.
EVENT_MODELS: dict[str, type[_Data]] = {
    "run.created": RunCreated,
    "run.resumed": RunResumed,
    "run.finished": RunFinished,
    "step.started": StepStarted,
    "step.finished": StepFinished,
    "handoff.requested": HandoffRequested,
    "source.fetched": SourceFetched,
    "source.trust": SourceTrust,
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
