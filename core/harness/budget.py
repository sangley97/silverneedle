"""A budget shared by several investigations: turns, tokens and USD, counted once per model reply.

One investigation has its own Limits. A Budget is the cap on the whole check: the dispatcher
gives the same Budget to every worker, and each worker charges it after every successful model
reply. The loop asks before each model call, so a run that finds the budget spent stops with
BUDGET_EXHAUSTED and keeps what it has. Charges are counted under a lock, because workers run in
threads. Several workers can be in a model call when the cap is reached, so the total may pass
the cap by at most one reply per running worker; the report says so.

Failed attempts are not charged: a failed call returns no usage, so nothing is known to count.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field


@dataclass
class Budget:
    max_turns: int | None = None
    max_tokens: int | None = None
    max_usd: float | None = None
    turns: int = 0
    tokens: int = 0
    usd: float = 0.0
    usd_known: bool = True  # False once a reply came back without a cost; then USD is not enforced
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False, compare=False)

    def charge(self, turns: int, tokens: int, usd: float | None) -> None:
        with self._lock:
            self.turns += turns
            self.tokens += tokens
            if usd is None:
                self.usd_known = False
            else:
                self.usd += usd

    def exhausted(self) -> str | None:
        """The reason the budget is spent, or None while there is room for another model call."""
        with self._lock:
            if self.max_turns is not None and self.turns >= self.max_turns:
                return f"turn budget of {self.max_turns} spent"
            if self.max_tokens is not None and self.tokens >= self.max_tokens:
                return f"token budget of {self.max_tokens} spent"
            if self.max_usd is not None and self.usd_known and self.usd >= self.max_usd:
                return f"USD budget of {self.max_usd:.2f} spent"
            return None

    def snapshot(self) -> dict[str, object]:
        with self._lock:
            return {
                "max_turns": self.max_turns,
                "max_tokens": self.max_tokens,
                "max_usd": self.max_usd,
                "turns": self.turns,
                "tokens": self.tokens,
                "usd": round(self.usd, 6) if self.usd_known else None,
            }
