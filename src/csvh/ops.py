"""Row operations on a Table. They mutate the table in place, keeping physical order."""

from __future__ import annotations

from . import CsvhError
from .table import Table


def parse_assignments(items: list[str]) -> dict[str, str]:
    values: dict[str, str] = {}
    for item in items:
        if "=" not in item:
            raise CsvhError(f"expected column=value, got: {item!r}")
        col, val = item.split("=", 1)
        if col in values:
            raise CsvhError(f"column given twice: {col}")
        values[col] = val
    return values


def _check_columns(table: Table, values: dict[str, str]) -> None:
    unknown = [c for c in values if c not in table.columns]
    if unknown:
        raise CsvhError(f"unknown column(s): {', '.join(unknown)}")


def _require_key(key: list[str], values: dict[str, str], op: str) -> tuple[str, ...]:
    if not key:
        raise CsvhError(f"{op} requires a table with key columns")
    missing = [k for k in key if k not in values]
    if missing:
        raise CsvhError(f"{op} requires key column(s): {', '.join(missing)}")
    return tuple(values[k] for k in key)


def _matching(table: Table, cols: list[str], vals: tuple[str, ...]) -> list[int]:
    idx = [table.col_index(c) for c in cols]
    return [i for i, row in enumerate(table.rows)
            if tuple(row[j] for j in idx) == vals]


def _new_row(table: Table, values: dict[str, str]) -> list[str]:
    return [values.get(c, "") for c in table.columns]


def insert(table: Table, key: list[str], values: dict[str, str]) -> None:
    """Add a row; fails if a row with the same key already exists."""
    _check_columns(table, values)
    if key:
        k = _require_key(key, values, "insert")
        if _matching(table, key, k):
            raise CsvhError(f"key already exists: ({', '.join(k)})")
    table.rows.append(_new_row(table, values))


def append(table: Table, key: list[str], rows: list[dict[str, str]]) -> None:
    """Add rows at the end without checking keys (checked again at commit)."""
    for values in rows:
        _check_columns(table, values)
        if key:
            _require_key(key, values, "append")
    table.rows.extend(_new_row(table, v) for v in rows)


def update(table: Table, key: list[str], values: dict[str, str]) -> int:
    """Set the given columns on the row(s) with the given key; returns rows changed."""
    _check_columns(table, values)
    k = _require_key(key, values, "update")
    hits = _matching(table, key, k)
    if not hits:
        raise CsvhError(f"no row with key ({', '.join(k)})")
    for i in hits:
        for col, val in values.items():
            table.rows[i][table.col_index(col)] = val
    return len(hits)


def upsert(table: Table, key: list[str], values: dict[str, str]) -> str:
    """Update if the key exists, otherwise insert. Returns 'updated' or 'inserted'."""
    _check_columns(table, values)
    k = _require_key(key, values, "upsert")
    if _matching(table, key, k):
        update(table, key, values)
        return "updated"
    insert(table, key, values)
    return "inserted"


def delete(table: Table, key: list[str], values: dict[str, str]) -> int:
    """Delete rows matching all given column values (must include the key, if any)."""
    _check_columns(table, values)
    if not values:
        raise CsvhError("delete needs at least one column=value")
    if key:
        _require_key(key, values, "delete")
    cols = list(values)
    hits = set(_matching(table, cols, tuple(values[c] for c in cols)))
    if not hits:
        desc = ", ".join(f"{c}={v}" for c, v in values.items())
        raise CsvhError(f"no row matches {desc}")
    table.rows = [r for i, r in enumerate(table.rows) if i not in hits]
    return len(hits)
