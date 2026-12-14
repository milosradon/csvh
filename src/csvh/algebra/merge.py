"""Key-aware 3-way merge of canonical table states."""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from dataclasses import dataclass

from .errors import ChangeSetError, SchemaError
from .join import rows_join
from .schema import Key, Row, Schema

CELL, DELETE_MODIFY, ADD_ADD = "cell", "delete-modify", "add-add"
CONFLICT_COLUMNS = ("kind", "column", "base", "ours", "theirs", "resolved")
KEEP, DELETE_ROW = "keep", "delete"
OURS, THEIRS = "ours", "theirs"


@dataclass(frozen=True)
class Conflict:
    kind: str       # cell, delete-modify, add-add
    key: Key
    column: str     # empty for delete-modify
    base: str
    ours: str       # for delete-modify: "delete" or "keep"
    theirs: str


def rows_merge(schema: Schema, base: Iterable[Row], ours: Iterable[Row], theirs: Iterable[Row],
           conflicts: list[Conflict]) -> Iterator[Row]:
    """Merge two canonical states with their common base; yields merged canonical rows.

    Conflicts are appended to ``conflicts`` while iterating. Conflicting cells
    take *ours*; a row deleted on one side and modified on the other is kept
    (in its modified form).
    """
    schema.require_key("a key-aware merge")
    cols = schema.columns
    for k, (b, o, t) in rows_join(schema.key_of, base, ours, theirs,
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


def rows_merge_conflict_table(schema: Schema, conflicts: Iterable[Conflict], prefix: str = "_"
                   ) -> tuple[tuple[str, ...], Iterator[Row]]:
    """The conflict file: key columns plus _kind, _column, _base, _ours, _theirs, _resolved."""
    header = schema.key + tuple(prefix + c for c in CONFLICT_COLUMNS)
    rows = (c.key + (c.kind, c.column, c.base, c.ours, c.theirs, "") for c in conflicts)
    return header, rows


# ---- resolving ----------------------------------------------------------------------

@dataclass
class Resolutions:
    edits: dict[Key, dict[int, str]]    # key -> {column index: value}
    deletes: set[Key]


def rows_merge_read_resolutions(schema: Schema, header: tuple[str, ...], rows: Iterable[Row],
                     side: str | None = None, prefix: str = "_",
                     source: str = "conflict file") -> Resolutions:
    """Decisions from a filled-in conflict file.

    ``_resolved`` is ``ours``, ``theirs``, ``base`` (cell conflicts) or ``=<value>``
    (``=`` alone for an empty value); for delete-modify conflicts ``keep``, ``delete``,
    ``ours`` or ``theirs``. An empty ``_resolved`` takes ``side`` if given, and is an
    error otherwise.
    """
    expected = schema.key + tuple(prefix + c for c in CONFLICT_COLUMNS)
    if tuple(header) != expected:
        raise ChangeSetError(f"{source}: the header must be {', '.join(expected)}")
    nk = len(schema.key)
    edits: dict[Key, dict[int, str]] = {}
    deletes: set[Key] = set()
    unresolved = 0
    for line, row in enumerate(rows, start=2):
        key = tuple(row[:nk])
        kind, column, base, ours, theirs, res = row[nk:]
        where = f"{source}, line {line}"
        if not res:
            if side is None:
                unresolved += 1
                continue
            res = side
        if kind == DELETE_MODIFY:
            choice = {OURS: ours, THEIRS: theirs}.get(res, res)
            if choice not in (KEEP, DELETE_ROW):
                raise ChangeSetError(f"{where}: _resolved of a {kind} conflict must be "
                                     "keep, delete, ours or theirs")
            if choice == DELETE_ROW:
                deletes.add(key)
            continue
        if kind not in (CELL, ADD_ADD):
            raise ChangeSetError(f"{where}: unknown conflict kind {kind!r}")
        if column not in schema.columns or column in schema.key:
            raise ChangeSetError(f"{where}: {column!r} is not a non-key column of the table")
        if res == OURS:
            value = ours
        elif res == THEIRS:
            value = theirs
        elif res == "base" and kind == CELL:
            value = base
        elif res.startswith("="):
            value = res[1:]
        else:
            raise ChangeSetError(f"{where}: _resolved must be ours, theirs, "
                                 f"{'base, ' if kind == CELL else ''}or =<value> (got {res!r})")
        edits.setdefault(key, {})[schema.columns.index(column)] = value
    if unresolved:
        raise ChangeSetError(f"{source}: {unresolved} conflict(s) have no _resolved value; "
                             "fill them in, or use --ours or --theirs")
    both = deletes & edits.keys()
    if both:
        raise ChangeSetError(f"{source}: row ({schema.key_desc(next(iter(both)))}) "
                             "is deleted and also has cell resolutions")
    return Resolutions(edits, deletes)


def rows_merge_apply_resolutions(schema: Schema, rows: Iterable[Row], res: Resolutions
                                 ) -> Iterator[Row]:
    """The table with the decisions applied (fails at the end if a key is missing)."""
    seen: set[Key] = set()
    for row in rows:
        k = schema.key_of(row)
        if k in res.deletes:
            seen.add(k)
            continue
        cells = res.edits.get(k)
        if cells:
            seen.add(k)
            row = tuple(cells.get(i, v) for i, v in enumerate(row))
        yield row
    missing = (res.edits.keys() | res.deletes) - seen
    if missing:
        raise ChangeSetError(f"the table has no row with key "
                             f"({schema.key_desc(min(missing))}) named in the conflict file")
