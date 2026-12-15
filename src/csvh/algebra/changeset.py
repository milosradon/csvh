"""Change sets and applying deliveries to a canonical table stream."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field

from .errors import ChangeSetError, SchemaError
from .join import rows_join
from .rowdiff import DELETE, INSERT, UPDATE, UPSERT, RowChange, Summary
from .schema import Key, Row, Schema
from .sorting import DEFAULT_MAX_IN_MEMORY, rows_canonicalize, rows_sort

OPS = (INSERT, UPDATE, UPSERT, DELETE)


@dataclass(frozen=True)
class ChangeRow:
    op: str
    key: Key
    values: Row  # aligned with ChangeSet.columns


@dataclass
class ChangeSet:
    """A change set for one table, its rows sorted by key.

    ``columns`` are the change set's data columns in canonical order (they
    always include the key). ``rows`` is a single-use iterator; key uniqueness
    is checked while iterating.
    """

    schema: Schema
    columns: tuple[str, ...]
    rows: Iterator[ChangeRow]
    had_op_column: bool
    forced_op: str | None


def changeset_read(schema: Schema, header: tuple[str, ...], rows: Iterable[Row], *,
                   forced_op: str | None = None, op_column: str = "_op",
                   max_in_memory: int = DEFAULT_MAX_IN_MEMORY,
                   source: str = "change set") -> ChangeSet:
    """Validate a change set's header and prepare its rows, sorted by key.

    ``forced_op`` is set for the row commands (insert/update/upsert/delete);
    their files must not have an ``_op`` column. Without it, ``_op`` is
    optional and defaults to upsert.

    A table with a column named ``_op`` takes only the row commands; for
    them ``_op`` is an ordinary data column.
    """
    schema.require_key("a change set")
    if forced_op is not None and forced_op not in OPS:
        raise ChangeSetError(f"unknown operation: {forced_op}")
    op_is_data = op_column in schema.columns
    if op_is_data and forced_op is None:
        raise SchemaError(f"table has a column named {op_column!r}, so apply can't tell "
                          "operations from data; use insert, update, upsert or delete")
    has_op = op_column in header and not op_is_data
    if has_op and forced_op is not None:
        raise ChangeSetError(f"{source}: an {op_column!r} column is only allowed with apply")
    data_cols = [c for c in header if c != op_column or op_is_data]
    unknown = sorted(c for c in data_cols if c not in schema.columns)
    if unknown:
        raise ChangeSetError(f"{source}: unknown column(s): {', '.join(unknown)}")
    missing = [k for k in schema.key if k not in data_cols]
    if missing:
        raise ChangeSetError(f"{source}: key column(s) missing: {', '.join(missing)}")
    columns = tuple(sorted(data_cols))
    pos = {c: i for i, c in enumerate(header)}
    proj = tuple(pos[c] for c in columns)
    op_pos = pos.get(op_column)
    key_in_cols = tuple(columns.index(k) for k in schema.key)

    def to_items() -> Iterator[Row]:
        for lineno, r in enumerate(rows, start=2):
            op = forced_op or (r[op_pos] if op_pos is not None else "") or UPSERT
            if op not in OPS:
                raise ChangeSetError(f"{source}: row {lineno}: unknown {op_column} {op!r}")
            yield (op,) + tuple(r[i] for i in proj)

    def sort_key(item: Row):
        return tuple(item[1 + i] for i in key_in_cols)

    def change_rows() -> Iterator[ChangeRow]:
        prev = None
        for item in rows_sort(to_items(), sort_key, max_in_memory):
            k = sort_key(item)
            if k == prev:
                raise ChangeSetError(f"{source}: duplicate key ({schema.key_desc(k)})")
            prev = k
            yield ChangeRow(item[0], k, item[1:])

    return ChangeSet(schema, columns, change_rows(), has_op, forced_op)


@dataclass
class ApplyStats:
    """Filled in while the result of an apply is consumed."""

    summary: Summary = field(default_factory=Summary)
    changeset_rows: int = 0
    result_rows: int = 0
    deletes: int = 0
    ops_seen: set[str] = field(default_factory=set)


def changeset_apply(table: Iterable[Row], cs: ChangeSet, *,
                    stats: ApplyStats | None = None,
                    on_change: Callable[[RowChange], None] | None = None,
                    on_key: Callable[[Key, str], None] | None = None) -> Iterator[Row]:
    """Apply a change set to a canonical table stream; yields the new canonical rows.

    Errors (insert of an existing key, update or delete of a missing key) are
    raised during iteration, so consume the result completely before using it.
    ``on_change`` receives every effective row change, ``on_key`` every
    change-set key with its operation (in key order).
    """
    schema = cs.schema
    stats = stats if stats is not None else ApplyStats()
    col_idx = tuple(schema.index(c) for c in cs.columns)

    def changed(c: RowChange) -> None:
        stats.summary.add(c)
        if on_change:
            on_change(c)

    for k, (old, chg) in rows_join(lambda x: _key(schema, x), table, cs.rows,
                                    names=("table", "change set")):
        if len(old) > 1:
            raise SchemaError(f"duplicate key in table: ({schema.key_desc(k)})")
        row = old[0] if old else None
        if not chg:
            stats.result_rows += 1
            yield row  # type: ignore[misc]
            continue
        c = chg[0]
        stats.changeset_rows += 1
        stats.ops_seen.add(c.op)
        if on_key:
            on_key(k, c.op)
        desc = schema.key_desc(k)
        if c.op == DELETE:
            if row is None:
                raise ChangeSetError(f"delete: no row with key ({desc})")
            stats.deletes += 1
            changed(RowChange(DELETE, k, row, None))
            continue
        if row is None:
            if c.op == UPDATE:
                raise ChangeSetError(f"update: no row with key ({desc})")
            cells = [""] * len(schema.columns)
            for i, v in zip(col_idx, c.values):
                cells[i] = v
            new = tuple(cells)
            changed(RowChange(INSERT, k, None, new))
        else:
            if c.op == INSERT:
                raise ChangeSetError(f"insert: key already exists ({desc})")
            cells = list(row)
            for i, v in zip(col_idx, c.values):
                cells[i] = v
            new = tuple(cells)
            if new != row:
                changed(RowChange(UPDATE, k, row, new))
        stats.result_rows += 1
        yield new


def _key(schema: Schema, x) -> Key:
    return x.key if isinstance(x, ChangeRow) else schema.key_of(x)


def snapshot_read(schema: Schema, header: tuple[str, ...], rows: Iterable[Row], *,
                  op_column: str = "_op",
                  max_in_memory: int = DEFAULT_MAX_IN_MEMORY,
                  source: str = "snapshot") -> Iterator[Row]:
    """A snapshot delivery as canonical rows: exactly the table's columns, unique keys."""
    if op_column in header and op_column not in schema.columns:
        raise ChangeSetError(f"{source}: a snapshot must not have an {op_column!r} column")
    return rows_canonicalize(schema, header, rows, max_in_memory, what=source)
