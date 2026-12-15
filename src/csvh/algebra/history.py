"""Row versions over a history: the basis of ``trace`` and ``timeline``.

A history is given as steps in chronological order, each with the row changes
of one commit (the first step's changes are inserts from an empty table).
Memory grows with the number of rows open at a time (the table size), not with
the length of the history; the timeline itself is sorted externally.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from dataclasses import dataclass

from .errors import SchemaError
from .rowdiff import DELETE, INSERT, RowChange
from .schema import Key, Row, Schema
from .sorting import DEFAULT_MAX_IN_MEMORY, rows_sort


@dataclass(frozen=True)
class Step:
    commit: str
    date: str            # ISO 8601
    delivery: str = ""   # delivery record name, empty for a hand edit


@dataclass(frozen=True)
class Version:
    key: Key
    row: Row
    start: Step
    end: Step | None     # None: still current
    start_index: int     # position of ``start`` in the history


def history_trace(schema: Schema, steps: Iterable[tuple[Step, Iterable[RowChange]]],
          keys: set[Key] | None = None) -> Iterator[tuple[Step, RowChange]]:
    """Every change of the given keys (all keys if None), in history order."""
    schema.require_key("trace")
    for step, changes in steps:
        for c in changes:
            if keys is None or c.key in keys:
                yield step, c


def history_versions(schema: Schema, steps: Iterable[tuple[Step, Iterable[RowChange]]],
                 keys: set[Key] | None = None) -> Iterator[Version]:
    """Versions of each row: closed ones as they close, then the current ones."""
    schema.require_key("row versions")
    open_: dict[Key, tuple[Row, Step, int]] = {}
    for idx, (step, changes) in enumerate(steps):
        for c in changes:
            if keys is not None and c.key not in keys:
                continue
            if c.op == INSERT:
                if c.key in open_:
                    raise SchemaError(f"step {step.commit[:10]}: inserts key "
                                      f"({schema.key_desc(c.key)}), which already has a row")
            else:
                if c.key not in open_:
                    raise SchemaError(f"step {step.commit[:10]}: changes key "
                                      f"({schema.key_desc(c.key)}), which has no row")
                row, start, sidx = open_.pop(c.key)
                yield Version(c.key, row, start, step, sidx)
            if c.op != DELETE:
                open_[c.key] = (c.new, step, idx)  # type: ignore[assignment]
    for k, (row, start, sidx) in open_.items():
        yield Version(k, row, start, None, sidx)


TIMELINE_COLUMNS = ("valid_from", "valid_to", "from_commit", "to_commit", "delivery")


def history_timeline(schema: Schema, versions: Iterable[Version], prefix: str = "_",
             max_in_memory: int = DEFAULT_MAX_IN_MEMORY
             ) -> tuple[tuple[str, ...], Iterator[Row]]:
    """The history as one table (type 2 slowly changing dimension).

    One row per row version: the table's columns plus ``_valid_from``,
    ``_valid_to`` (empty while current), ``_from_commit``, ``_to_commit`` and
    ``_delivery`` (the delivery that created the version, empty for hand
    edits). Sorted by key, then by time.
    """
    extra = tuple(prefix + c for c in TIMELINE_COLUMNS)
    clash = [c for c in extra if c in schema.columns]
    if clash:
        raise SchemaError(f"table already has column(s) {', '.join(clash)}; use another prefix")
    n = len(schema.columns)

    def raw() -> Iterator[Row]:
        for v in versions:
            end_date = v.end.date if v.end else ""
            end_commit = v.end.commit if v.end else ""
            yield v.row + (v.start.date, end_date, v.start.commit, end_commit,
                           v.start.delivery, f"{v.start_index:012d}")

    def key(r: Row):
        return (schema.key_of(r[:n]), r[-1])

    rows = (r[:-1] for r in rows_sort(raw(), key, max_in_memory))
    return schema.columns + extra, rows
