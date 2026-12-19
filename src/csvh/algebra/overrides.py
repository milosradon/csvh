"""Overrides: what a replayed entry sets back after a rewrite (docs/plan.md, 5e).

When an entry is replayed on a new parent P' instead of its old parent P, with
the result R', an override is

- a cell with P(cell) != P'(cell) and R'(cell) != P'(cell): the rewrite
  changed it, and the entry changes it again, usually back (``cell``);
- a row in P' but not in P that R' lacks: the entry deletes a row the rewrite
  added (``delete``);
- a row in P but not in P' that R' has: the entry brings back a row the
  rewrite deleted (``restore``).

Tables without key columns compare rows as a multiset, so they have only the
row kinds. Everything streams canonical rows.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from dataclasses import dataclass

from .join import rows_join
from .schema import Key, Row, Schema

CELL_OVERRIDE, DELETE_OVERRIDE, RESTORE_OVERRIDE = "cell", "delete", "restore"
OVERRIDE_COLUMNS = ("_table", "_key", "_entry", "_kind", "_column", "_before", "_rewritten",
                    "_replayed")


@dataclass(frozen=True)
class Override:
    kind: str                # CELL_OVERRIDE, DELETE_OVERRIDE, RESTORE_OVERRIDE
    key: Key                 # the row's key (keyless tables: the whole row)
    column: str = ""         # CELL_OVERRIDE only
    before: str = ""         # the cell in P ("" if the row isn't there)
    rewritten: str = ""      # in P'
    replayed: str = ""       # in R'


@dataclass
class OverrideCount:
    restored: int = 0
    deleted: int = 0
    cells: int = 0

    def add(self, o: Override) -> None:
        if o.kind == CELL_OVERRIDE:
            self.cells += 1
        elif o.kind == DELETE_OVERRIDE:
            self.deleted += 1
        else:
            self.restored += 1

    def __bool__(self) -> bool:
        return bool(self.restored or self.deleted or self.cells)

    def __str__(self) -> str:
        return f"+{self.restored} -{self.deleted} ~{self.cells}"

    def as_dict(self) -> dict[str, int]:
        return {"restored": self.restored, "deleted": self.deleted, "cells": self.cells}


def rows_overrides(schema: Schema, old_parent: Iterable[Row], new_parent: Iterable[Row],
                   result: Iterable[Row]) -> Iterator[Override]:
    """The overrides of an entry replayed on ``new_parent`` instead of ``old_parent``."""
    names = ("the old parent", "the new parent", "the replayed result")
    if not schema.keyed:
        yield from _keyless(schema, old_parent, new_parent, result, names)
        return
    values = [i for i, c in enumerate(schema.columns) if i not in schema.key_idx]
    for k, (p, n, r) in rows_join(schema.key_of, old_parent, new_parent, result, names=names):
        p0, n0, r0 = (p[0] if p else None), (n[0] if n else None), (r[0] if r else None)
        if n0 is not None and p0 is None and r0 is None:
            yield Override(DELETE_OVERRIDE, k)
        elif p0 is not None and n0 is None and r0 is not None:
            yield Override(RESTORE_OVERRIDE, k)
        elif n0 is not None and r0 is not None:
            for i in values:
                before = p0[i] if p0 is not None else None
                if before != n0[i] and r0[i] != n0[i]:
                    yield Override(CELL_OVERRIDE, k, schema.columns[i], before or "", n0[i],
                                   r0[i])


def _keyless(schema: Schema, old_parent: Iterable[Row], new_parent: Iterable[Row],
             result: Iterable[Row], names: tuple[str, ...]) -> Iterator[Override]:
    for row, (p, n, r) in rows_join(schema.sort_key, old_parent, new_parent, result,
                                    names=names):
        added, removed = max(0, len(n) - len(p)), max(0, len(p) - len(n))
        for _ in range(min(added, max(0, len(n) - len(r)))):
            yield Override(DELETE_OVERRIDE, row)
        for _ in range(min(removed, max(0, len(r) - len(n)))):
            yield Override(RESTORE_OVERRIDE, row)
