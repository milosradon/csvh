"""History plans: a table's history as dated entries (docs/plan.md, section 5c).

``history export`` writes a plan, ``history rebuild`` builds a history from one.
An entry's source is an existing delivery, an existing commit without a
delivery (a hand edit, ``add``, a merge), or a snapshot file.
"""

from __future__ import annotations

from dataclasses import dataclass

PLAN_COLUMNS = ("date", "table", "source", "label")
DELIVERY_SOURCE = "delivery:"
COMMIT_SOURCE = "commit:"


@dataclass(frozen=True)
class PlanEntry:
    date: str       # UTC ISO 8601, e.g. 2024-01-31T00:00:00Z
    table: str
    source: str     # delivery:<id>, commit:<sha>, or a file path
    label: str = ""

    @property
    def delivery(self) -> str | None:
        return self.source.removeprefix(DELIVERY_SOURCE) \
            if self.source.startswith(DELIVERY_SOURCE) else None

    @property
    def commit(self) -> str | None:
        return self.source.removeprefix(COMMIT_SOURCE) \
            if self.source.startswith(COMMIT_SOURCE) else None

    def row(self) -> tuple[str, ...]:
        return (self.date, self.table, self.source, self.label)


def plan_delivery(date: str, table: str, name: str, label: str = "") -> PlanEntry:
    return PlanEntry(date, table, DELIVERY_SOURCE + name, label)


def plan_commit(date: str, table: str, sha: str) -> PlanEntry:
    return PlanEntry(date, table, COMMIT_SOURCE + sha)
