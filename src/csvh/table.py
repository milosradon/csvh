"""In-memory csv table with physical and canonical serialization."""

from __future__ import annotations

import csv
import io
from collections import Counter
from pathlib import Path

from . import CsvhError


class Table:
    """A csv table: an ordered header and rows of string cells.

    The physical order of columns and rows is kept as read, so editing a
    working file does not reshuffle it. Identity is defined by
    :meth:`canonical_bytes`, which ignores column and row order.
    """

    def __init__(self, columns: list[str], rows: list[list[str]] | None = None):
        if len(set(columns)) != len(columns):
            dups = sorted(c for c, n in Counter(columns).items() if n > 1)
            raise CsvhError(f"duplicate column name(s): {', '.join(dups)}")
        self.columns = list(columns)
        self.rows = [list(r) for r in (rows or [])]

    # ---- parsing / serialization -------------------------------------

    @classmethod
    def from_text(cls, text: str, source: str = "<csv>") -> "Table":
        reader = csv.reader(io.StringIO(text, newline=""))
        try:
            columns = next(reader)
        except StopIteration:
            return cls([], [])
        rows = []
        width = len(columns)
        for lineno, row in enumerate(reader, start=2):
            if not row:  # blank line
                continue
            if len(row) > width:
                raise CsvhError(
                    f"{source}: line {lineno} has {len(row)} fields, header has {width}"
                )
            rows.append(row + [""] * (width - len(row)))
        return cls(columns, rows)

    @classmethod
    def from_bytes(cls, data: bytes, source: str = "<csv>") -> "Table":
        return cls.from_text(data.decode("utf-8-sig"), source)

    @classmethod
    def read(cls, path: Path | str) -> "Table":
        path = Path(path)
        try:
            data = path.read_bytes()
        except FileNotFoundError:
            raise CsvhError(f"table file not found: {path}") from None
        return cls.from_bytes(data, str(path))

    @staticmethod
    def _serialize(columns: list[str], rows: list[list[str]]) -> bytes:
        if not columns:
            return b""
        buf = io.StringIO(newline="")
        writer = csv.writer(buf, lineterminator="\n", quoting=csv.QUOTE_MINIMAL)
        writer.writerow(columns)
        writer.writerows(rows)
        return buf.getvalue().encode("utf-8")

    def to_bytes(self) -> bytes:
        """Serialize in physical (current) order."""
        return self._serialize(self.columns, self.rows)

    def write(self, path: Path | str) -> None:
        Path(path).write_bytes(self.to_bytes())

    def canonical(self) -> "Table":
        """Columns sorted by name, rows sorted lexicographically."""
        order = sorted(range(len(self.columns)), key=lambda i: self.columns[i])
        columns = [self.columns[i] for i in order]
        rows = sorted([row[i] for i in order] for row in self.rows)
        return Table(columns, rows)

    def canonical_bytes(self) -> bytes:
        c = self.canonical()
        return self._serialize(c.columns, c.rows)

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, Table):
            return NotImplemented
        return self.canonical_bytes() == other.canonical_bytes()

    # ---- row access ---------------------------------------------------

    def col_index(self, name: str) -> int:
        try:
            return self.columns.index(name)
        except ValueError:
            raise CsvhError(f"unknown column: {name}") from None

    def row_dict(self, row: list[str]) -> dict[str, str]:
        return dict(zip(self.columns, row))

    def dicts(self) -> list[dict[str, str]]:
        return [self.row_dict(r) for r in self.rows]

    def has_columns(self, names: list[str]) -> bool:
        return all(n in self.columns for n in names)

    def key_of(self, row: list[str], key: list[str]) -> tuple[str, ...]:
        return tuple(row[self.col_index(k)] for k in key)

    def duplicate_keys(self, key: list[str]) -> list[tuple[str, ...]]:
        if not key:
            return []
        counts = Counter(self.key_of(r, key) for r in self.rows)
        return sorted(k for k, n in counts.items() if n > 1)
