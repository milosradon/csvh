"""History plans: a table's history as dated entries (docs/plan.md, section 5c).

``history export`` writes a plan, ``history rebuild`` builds a history from one.
An entry's source is an existing delivery, an existing commit without a
delivery (a hand edit, a merge), or a snapshot file. Its action says what
becomes of it: every existing commit of the table has a row, so dropping one
is stated, not implied by a missing line.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field

PLAN_COLUMNS = ("date", "table", "source", "action", "label")
DELIVERY_SOURCE = "delivery:"
COMMIT_SOURCE = "commit:"

KEEP, DROP, NEW_ENTRY = "keep", "drop", "new"
PATCH_ACTION, SNAPSHOT_ACTION = "patch", "snapshot"      # planned (docs/plan.md, 5e)
ACTIONS = (KEEP, PATCH_ACTION, SNAPSHOT_ACTION, DROP, NEW_ENTRY)


@dataclass(frozen=True)
class PlanEntry:
    date: str       # UTC ISO 8601, e.g. 2024-01-31T00:00:00Z
    table: str
    source: str     # delivery:<id>, commit:<sha>, or a file path
    label: str = ""
    encoding: str = ""                            # of a file source; "" = the default
    action: str = KEEP                            # one of ACTIONS
    line: int = field(default=0, compare=False)   # in the plan file, for messages

    @property
    def delivery(self) -> str | None:
        return self.source.removeprefix(DELIVERY_SOURCE) \
            if self.source.startswith(DELIVERY_SOURCE) else None

    @property
    def commit(self) -> str | None:
        return self.source.removeprefix(COMMIT_SOURCE) \
            if self.source.startswith(COMMIT_SOURCE) else None

    def row(self) -> tuple[str, ...]:
        return (self.date, self.table, self.source, self.action, self.label)

    def action_error(self) -> str | None:
        """Why the entry's action isn't allowed on its source, or None."""
        if self.action not in ACTIONS:
            return f"unknown action {self.action!r} (allowed: {', '.join(ACTIONS)})" \
                if self.action else f"the action is empty (allowed: {', '.join(ACTIONS)})"
        if self.action in (PATCH_ACTION, SNAPSHOT_ACTION):
            return f"the action {self.action} is not supported yet"
        if self.commit is not None:
            return None if self.action == KEEP else \
                f"{self.source} isn't a delivery: its action can only be keep"
        if self.delivery is not None:
            return None if self.action in (KEEP, DROP) else \
                f"{self.source} is an existing delivery: its action can be keep or drop"
        return None if self.action == NEW_ENTRY else \
            f"{self.source} is a file: its action can only be new"


def plan_delivery(date: str, table: str, name: str, label: str = "") -> PlanEntry:
    return PlanEntry(date, table, DELIVERY_SOURCE + name, label)


def plan_commit(date: str, table: str, sha: str) -> PlanEntry:
    return PlanEntry(date, table, COMMIT_SOURCE + sha)


def plan_keep(old_positions: Sequence[int | None], anchors: Sequence[bool]) -> list[bool]:
    """Which entries of a table's new sequence keep their place in the history.

    ``old_positions[j]`` is where entry j's commit is now (None for a new
    entry); ``anchors[j]`` marks commits that can't move. The kept entries are
    the largest set whose old positions increase along the new sequence, with
    every anchor in it; the others are placed anew. An unchanged sequence
    keeps everything. Raises ValueError if the anchors are out of order.
    """
    n = len(old_positions)
    big = n + 1
    best: list[int] = [0] * n
    prev: list[int] = [-1] * n
    for j, pos in enumerate(old_positions):
        if pos is None:
            continue
        best[j] = big if anchors[j] else 1
        for i in range(j):
            q = old_positions[i]
            if q is not None and q < pos and best[i] + (big if anchors[j] else 1) > best[j]:
                best[j] = best[i] + (big if anchors[j] else 1)
                prev[j] = i
    keep = [False] * n
    if n and max(best) > 0:
        j = max(range(n), key=lambda k: best[k])
        while j >= 0:
            keep[j] = True
            j = prev[j]
    if any(a and not k for a, k in zip(anchors, keep)):
        raise ValueError("commits that can't move are out of order")
    return keep
