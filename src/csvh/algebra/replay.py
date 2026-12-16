"""Replaying a table's commits on a new base (docs/plan.md, section 5c).

When a snapshot is inserted into the past, or deliveries are moved, every later
commit that changed the table is rebuilt on top of the new state of its
parent:

- a delivery applies its *delivered* change set again, with its command and
  the strict checks. Its record is recomputed, because whether the change set
  covers every key of the result can change with the base;
- a snapshot is its own rows, whatever the base;
- any other change (a hand edit) is merged per cell: base = its old parent,
  ours = its new parent, theirs = the commit.

Everything here streams canonical rows and raises ``ReplayError`` when the
commit can't be replayed.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator

from .changeset import ApplyStats, changeset_apply, changeset_read
from .delivery import DeliveryRecord, KeyCollector, delivery_record
from .errors import ChangeSetError, ReplayError, SchemaError
from .merge import Conflict, rows_merge
from .schema import Row, Schema

KeysFile = tuple[tuple[str, ...], list[Row]]


class DeliveryReplay:
    """A delivery replayed on a new base.

    Iterate ``rows`` completely (the new table state), then call ``record()``.
    Errors of the strict checks are raised as ``ReplayError`` while iterating.
    """

    def __init__(self, schema: Schema, record: DeliveryRecord, header: tuple[str, ...],
                 delivered: Iterable[Row], base: Iterable[Row], op_column: str = "_op"):
        self.original = record
        self._done = record.is_snapshot
        if record.is_snapshot:
            self.rows: Iterator[Row] = iter(delivered)
            return
        self._cs = changeset_read(schema, header, delivered, op_column=op_column,
                                  forced_op=None if record.command == "apply"
                                  else record.command)
        self._stats, self._keys = ApplyStats(), KeyCollector()
        self._op_column = op_column
        self.rows = self._apply(base)

    def _apply(self, base: Iterable[Row]) -> Iterator[Row]:
        try:
            yield from changeset_apply(base, self._cs, stats=self._stats, on_key=self._keys)
        except (ChangeSetError, SchemaError) as e:
            raise ReplayError(f"{self.original.command} {self.original.name}: {e}") from None
        self._done = True

    def record(self) -> tuple[DeliveryRecord, KeysFile | None]:
        """The record for the replayed delivery (same provenance), and its keys file."""
        if self.original.is_snapshot:
            return self.original, None
        if not self._done:
            raise RuntimeError("consume DeliveryReplay.rows before asking for the record")
        rec, keys = delivery_record(self.original.command, self._cs, self._stats,
                                    self.original.provenance, self._keys, self._op_column)
        return rec, keys


def replay_edit(schema: Schema, old_parent: Iterable[Row], new_parent: Iterable[Row],
                commit: Iterable[Row]) -> Iterator[Row]:
    """A commit that isn't a delivery, rebuilt on a new parent by a 3-way merge per cell.

    Only the cells the commit changed carry over. Raises ``ReplayError`` at the
    first conflict: a cell both the new parent and the commit changed to
    different values, a row deleted on one side and modified on the other, or
    a row both added differently.
    """
    conflicts: list[Conflict] = []
    try:
        for row in rows_merge(schema, old_parent, new_parent, commit, conflicts):
            if conflicts:
                break
            yield row
    except SchemaError as e:
        raise ReplayError(f"cannot merge the change: {e}") from None
    if conflicts:
        c = conflicts[0]
        where = f"key ({schema.key_desc(c.key)})" + (f", column {c.column}" if c.column else "")
        raise ReplayError(f"{c.kind} conflict at {where}: the new base has {c.ours!r}, "
                          f"the commit {c.theirs!r}")
