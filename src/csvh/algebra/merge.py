"""Key-aware 3-way merge of canonical table states."""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from dataclasses import dataclass

from .errors import SchemaError
from .join import merge_join
from .schema import Key, Row, Schema

CELL, DELETE_MODIFY, ADD_ADD = "cell", "delete-modify", "add-add"
CONFLICT_COLUMNS = ("kind", "column", "base", "ours", "theirs", "resolved")


@dataclass(frozen=True)
class Conflict:
    kind: str       # cell, delete-modify, add-add
    key: Key
    column: str     # empty for delete-modify
    base: str
    ours: str       # for delete-modify: "delete" or "keep"
    theirs: str


def merge3(schema: Schema, base: Iterable[Row], ours: Iterable[Row], theirs: Iterable[Row],
           conflicts: list[Conflict]) -> Iterator[Row]:
    """Merge two canonical states with their common base; yields merged canonical rows.

    Conflicts are appended to ``conflicts`` while iterating. Conflicting cells
    take *ours*; a row deleted on one side and modified on the other is kept
    (in its modified form).
    """
    schema.require_key("a key-aware merge")
    cols = schema.columns
    for k, (b, o, t) in merge_join(schema.key_of, base, ours, theirs,
                                   names=("base", "ours", "theirs")):
        if len(b) > 1 or len(o) > 1 or len(t) > 1:
            raise SchemaError(f"duplicate key ({schema.key_desc(k)})")
        rb, ro, rt = (b[0] if b else None), (o[0] if o else None), (t[0] if t else None)

        if rb is None:
            if ro is None or rt is None:
                yield ro or rt  # type: ignore[misc]  # added on one side
                continue
            yield _cells(k, None, ro, rt, cols, conflicts, ADD_ADD)
            continue

        if ro is None and rt is None:
            continue                                   # deleted on both sides
        if ro is None or rt is None:
            other = rt if ro is None else ro
            if other == rb:
                continue                               # deleted on one side, untouched on the other
            ours_says, theirs_says = ("delete", "keep") if ro is None else ("keep", "delete")
            conflicts.append(Conflict(DELETE_MODIFY, k, "", "", ours_says, theirs_says))
            yield other
            continue

        yield _cells(k, rb, ro, rt, cols, conflicts, CELL)


def _cells(k: Key, rb: Row | None, ro: Row, rt: Row, cols: tuple[str, ...],
           conflicts: list[Conflict], kind: str) -> Row:
    out = []
    for i, c in enumerate(cols):
        vb = rb[i] if rb is not None else None
        vo, vt = ro[i], rt[i]
        if vo == vt or vt == vb:
            out.append(vo)
        elif vo == vb:
            out.append(vt)
        else:
            conflicts.append(Conflict(kind, k, c, vb or "", vo, vt))
            out.append(vo)
    return tuple(out)


def conflict_table(schema: Schema, conflicts: Iterable[Conflict], prefix: str = "_"
                   ) -> tuple[tuple[str, ...], Iterator[Row]]:
    """The conflict file: key columns plus _kind, _column, _base, _ours, _theirs, _resolved."""
    header = schema.key + tuple(prefix + c for c in CONFLICT_COLUMNS)
    rows = (c.key + (c.kind, c.column, c.base, c.ours, c.theirs, "") for c in conflicts)
    return header, rows
