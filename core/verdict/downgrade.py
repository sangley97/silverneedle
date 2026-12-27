"""Lowering a label needs a person's approval. The code enforces this; no model decides it.

Severity order, lightest to heaviest: NO_ISSUES_SEEN, INSUFFICIENT, REVIEW, NOT_RECOMMENDED.
A new label that is the same or heavier is always accepted. A lighter one is accepted only
with an Approval that names a reviewer and gives a reason. Without it the label stays at the
earlier, heavier value, and the note says why.
"""

from __future__ import annotations

from dataclasses import dataclass

from core.verdict.verdict import Label

SEVERITY = {
    Label.NO_ISSUES_SEEN: 0,
    Label.INSUFFICIENT: 1,
    Label.REVIEW: 2,
    Label.NOT_RECOMMENDED: 3,
}


@dataclass(frozen=True)
class Approval:
    reviewer: str
    reason: str

    def is_complete(self) -> bool:
        return bool(self.reviewer.strip()) and bool(self.reason.strip())


def gate_label(before: Label, proposed: Label, approval: Approval | None = None) -> tuple[Label, str | None]:
    """Return (label to publish, note). The note is None when nothing was lowered or blocked."""
    if SEVERITY[proposed] >= SEVERITY[before]:
        return proposed, None
    if approval is not None and approval.is_complete():
        return proposed, f"lowered from {before.value} to {proposed.value} by {approval.reviewer.strip()}: {approval.reason.strip()}"
    return before, (
        f"lowering from {before.value} to {proposed.value} needs a person's approval with a reason; "
        f"kept {before.value}"
    )
