"""Row-level differences between two table states."""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field

from ..csvio import parse_line
from .errors import SchemaError
from .join import rows_join
from .schema import Key, Row, Schema

INSERT, UPDATE, DELETE, UPSERT = "insert", "update", "delete", "upsert"


@dataclass(frozen=True)
class RowChange:
    """One row's change. ``old`` is None for inserts, ``new`` is None for deletes."""

    op: str
    key: Key
    old: Row | None
    new: Row | None

    def cells(self, schema: Schema) -> list[tuple[str, str, str]]:
        """(column, old, new) for every cell that differs (updates only)."""
        if self.old is None or self.new is None:
            return []
        return [(c, o, n) for c, o, n in zip(schema.columns, self.old, self.new) if o != n]


@dataclass
class Summary:
    inserted: int = 0
    deleted: int = 0
    updated: int = 0

    def add(self, change: RowChange) -> None:
        if change.op == INSERT:
            self.inserted += 1
        elif change.op == DELETE:
            self.deleted += 1
        else:
            self.updated += 1

    @property
    def empty(self) -> bool:
        return not (self.inserted or self.deleted or self.updated)

    def __str__(self) -> str:
        return f"+{self.inserted} -{self.deleted} ~{self.updated}"


def rows_diff_summarize(changes: Iterable[RowChange]) -> Summary:
    s = Summary()
    for c in changes:
        s.add(c)
    return s


def rows_diff(schema: Schema, old: Iterable[Row], new: Iterable[Row]) -> Iterator[RowChange]:
    """Merge-join diff of two canonical (sorted) states of the same table.

    Keyless tables are compared as multisets: only inserts and deletes.
    """
    for k, (a, b) in rows_join(schema.sort_key, old, new, names=("old state", "new state")):
        if schema.keyed:
            if len(a) > 1 or len(b) > 1:
                raise SchemaError(f"duplicate key ({schema.key_desc(k)})")
            if a and b:
                if a[0] != b[0]:
                    yield RowChange(UPDATE, k, a[0], b[0])
            elif a:
                yield RowChange(DELETE, k, a[0], None)
            else:
                yield RowChange(INSERT, k, None, b[0])
        else:
            for _ in range(len(a) - len(b)):
                yield RowChange(DELETE, (), a[0], None)
            for _ in range(len(b) - len(a)):
                yield RowChange(INSERT, (), None, b[0])


@dataclass(frozen=True)
class Hunk:
    """A hunk of a line diff between two canonical blobs (as from ``git diff -U0``).

    Line numbers are 1-based; line 1 is the header. ``removed``/``added`` are
    the lines without terminators.
    """

    old_start: int
    removed: tuple[str, ...] = field(default=())
    new_start: int = 0
    added: tuple[str, ...] = field(default=())

    def touches_header(self) -> bool:
        return (bool(self.removed) and self.old_start <= 1) or \
               (bool(self.added) and self.new_start <= 1)


def rows_diff_pair_hunks(schema: Schema, hunks: Iterable[Hunk], source: str = "diff"
                         ) -> list[RowChange]:
    """Turn line hunks of two canonical blobs into row changes, sorted by key.

    Raises SchemaError if the header changed (the column set is fixed).
    """
    width = len(schema.columns)
    removed: list[Row] = []
    added: list[Row] = []
    for h in hunks:
        if h.touches_header():
            raise SchemaError("the column set changed; columns of a table are fixed")
        removed += [parse_line(line, width, source) for line in h.removed]
        added += [parse_line(line, width, source) for line in h.added]

    if not schema.keyed:
        ca, cb = Counter(removed), Counter(added)
        out = [RowChange(DELETE, (), r, None) for r in sorted((ca - cb).elements())]
        out += [RowChange(INSERT, (), None, r) for r in sorted((cb - ca).elements())]
        return sorted(out, key=lambda c: (c.old or c.new, c.op))

    def by_key(rows: list[Row], side: str) -> dict[Key, Row]:
        d: dict[Key, Row] = {}
        for r in rows:
            k = schema.key_of(r)
            if k in d:
                raise SchemaError(f"duplicate key in {side} state: ({schema.key_desc(k)})")
            d[k] = r
        return d

    a, b = by_key(removed, "old"), by_key(added, "new")
    out = []
    for k in sorted(a.keys() | b.keys()):
        if k in a and k in b:
            if a[k] != b[k]:
                out.append(RowChange(UPDATE, k, a[k], b[k]))
        elif k in a:
            out.append(RowChange(DELETE, k, a[k], None))
        else:
            out.append(RowChange(INSERT, k, None, b[k]))
    return out


def rows_diff_to_changeset(schema: Schema, changes: Iterable[RowChange],
                        op_column: str = "_op") -> tuple[tuple[str, ...], Iterator[Row]]:
    """Exact change set (header, rows) for row changes, ready to write as csv.

    Inserts and updates carry the full new row, deletes only the key.
    ``_op`` is insert, update or delete, never upsert.
    """
    schema.require_key("an effective change set")
    if op_column in schema.columns:
        raise SchemaError(f"table already has a column named {op_column!r}")
    header = schema.columns + (op_column,)

    def rows() -> Iterator[Row]:
        for c in changes:
            if c.op == DELETE:
                cells = [""] * len(schema.columns)
                for i, v in zip(schema.key_idx, c.key):
                    cells[i] = v
                yield tuple(cells) + (DELETE,)
            else:
                yield c.new + (c.op,)  # type: ignore[operator]

    return header, rows()
