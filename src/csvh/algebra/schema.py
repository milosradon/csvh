"""Table schema: the fixed column set and key of a table."""

from __future__ import annotations

from dataclasses import dataclass

from .errors import SchemaError

Row = tuple[str, ...]
Key = tuple[str, ...]


@dataclass(frozen=True)
class Schema:
    """Columns in canonical order (sorted by name) and the key in declared order.

    A table without key columns is compared as a multiset of rows.
    """

    columns: tuple[str, ...]
    key: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not self.columns:
            raise SchemaError("a table needs at least one column")
        if tuple(sorted(self.columns)) != self.columns:
            raise SchemaError("schema columns must be in canonical (sorted) order")
        if len(set(self.columns)) != len(self.columns):
            raise SchemaError("duplicate column names")
        missing = [k for k in self.key if k not in self.columns]
        if missing:
            raise SchemaError(f"key column(s) not in table: {', '.join(missing)}")
        if len(set(self.key)) != len(self.key):
            raise SchemaError("key column listed twice")
        object.__setattr__(self, "_key_idx", tuple(self.columns.index(k) for k in self.key))

    @classmethod
    def of(cls, columns, key=()) -> "Schema":
        return cls(tuple(sorted(columns)), tuple(key))

    @property
    def keyed(self) -> bool:
        return bool(self.key)

    @property
    def key_idx(self) -> tuple[int, ...]:
        return self._key_idx  # type: ignore[attr-defined]

    def index(self, column: str) -> int:
        try:
            return self.columns.index(column)
        except ValueError:
            raise SchemaError(f"unknown column: {column}") from None

    def key_of(self, row: Row) -> Key:
        return tuple(row[i] for i in self.key_idx)

    def sort_key(self, row: Row):
        """Canonical row order: by key; keyless tables by the whole row."""
        return self.key_of(row) if self.key else row

    def require_key(self, what: str) -> None:
        if not self.key:
            raise SchemaError(f"{what} needs a table with key columns")

    def key_desc(self, key: Key) -> str:
        return ", ".join(f"{c}={v}" for c, v in zip(self.key, key))

    def project_from(self, header: tuple[str, ...]) -> tuple[int, ...]:
        """Indices that reorder a row with ``header`` into schema order.

        The header must contain exactly the schema's columns.
        """
        missing = sorted(set(self.columns) - set(header))
        extra = sorted(set(header) - set(self.columns))
        if missing or extra:
            parts = []
            if missing:
                parts.append(f"missing column(s): {', '.join(missing)}")
            if extra:
                parts.append(f"unknown column(s): {', '.join(extra)}")
            raise SchemaError("column set differs from the table: " + "; ".join(parts))
        pos = {c: i for i, c in enumerate(header)}
        return tuple(pos[c] for c in self.columns)
