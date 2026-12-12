"""Row- and cell-level differences between two tables, ignoring row/column order."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field

from .table import Table


@dataclass
class TableDiff:
    columns: list[str]                       # union, sorted
    key: list[str]                           # key used for matching ([] = multiset diff)
    added_columns: list[str] = field(default_factory=list)
    removed_columns: list[str] = field(default_factory=list)
    added: list[dict[str, str]] = field(default_factory=list)
    removed: list[dict[str, str]] = field(default_factory=list)
    # (key tuple, [(column, old, new), ...])
    changed: list[tuple[tuple[str, ...], list[tuple[str, str, str]]]] = field(default_factory=list)

    @property
    def empty(self) -> bool:
        return not (self.added_columns or self.removed_columns or self.added
                    or self.removed or self.changed)

    def summary(self) -> str:
        parts = [f"+{len(self.added)}", f"-{len(self.removed)}", f"~{len(self.changed)}"]
        s = " ".join(parts) + " rows"
        if self.added_columns or self.removed_columns:
            s += f", +{len(self.added_columns)} -{len(self.removed_columns)} columns"
        return s


def _usable_key(t: Table, key: list[str]) -> bool:
    return bool(key) and t.has_columns(key) and not t.duplicate_keys(key)


def diff_tables(a: Table, b: Table, key_a: list[str], key_b: list[str] | None = None) -> TableDiff:
    key_b = key_a if key_b is None else key_b
    columns = sorted(set(a.columns) | set(b.columns))
    key = key_a if (key_a == key_b and _usable_key(a, key_a) and _usable_key(b, key_a)) else []
    d = TableDiff(columns=columns, key=key,
                  added_columns=sorted(set(b.columns) - set(a.columns)),
                  removed_columns=sorted(set(a.columns) - set(b.columns)))

    def full(t: Table) -> list[dict[str, str]]:
        return [{c: r.get(c, "") for c in columns} for r in t.dicts()]

    rows_a, rows_b = full(a), full(b)

    if key:
        ia = {tuple(r[k] for k in key): r for r in rows_a}
        ib = {tuple(r[k] for k in key): r for r in rows_b}
        for k in sorted(ia.keys() - ib.keys()):
            d.removed.append(ia[k])
        for k in sorted(ib.keys() - ia.keys()):
            d.added.append(ib[k])
        for k in sorted(ia.keys() & ib.keys()):
            cells = [(c, ia[k][c], ib[k][c]) for c in columns if ia[k][c] != ib[k][c]]
            if cells:
                d.changed.append((k, cells))
    else:
        ca = Counter(tuple(r[c] for c in columns) for r in rows_a)
        cb = Counter(tuple(r[c] for c in columns) for r in rows_b)
        for t in sorted((ca - cb).elements()):
            d.removed.append(dict(zip(columns, t)))
        for t in sorted((cb - ca).elements()):
            d.added.append(dict(zip(columns, t)))
    return d


def _fmt_row(row: dict[str, str]) -> str:
    return ", ".join(f"{c}={v}" for c, v in row.items())


def format_diff(d: TableDiff) -> str:
    lines = []
    for c in d.added_columns:
        lines.append(f"+ column {c}")
    for c in d.removed_columns:
        lines.append(f"- column {c}")
    for r in d.removed:
        lines.append(f"- {_fmt_row(r)}")
    for r in d.added:
        lines.append(f"+ {_fmt_row(r)}")
    for k, cells in d.changed:
        keydesc = ", ".join(f"{c}={v}" for c, v in zip(d.key, k))
        lines.append(f"~ {keydesc}")
        for c, old, new in cells:
            lines.append(f"    {c}: {old!r} -> {new!r}")
    return "\n".join(lines)
