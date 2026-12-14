"""``.csvh/tables.json``: the tracked registry of tables."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass

from ..algebra import Schema
from .errors import ConstantViolation, DomainError

FORMAT = 2     # canonical format version: 1 = comma-separated, 2 = semicolon-separated
STORAGES = ("file", "sharded")
_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
_BAD_PATH = re.compile(r'[\s*?\[\]\\!#"]')


def check_name(name: str) -> None:
    if not _NAME.match(name):
        raise DomainError(f"invalid table name {name!r} (use letters, digits, '.', '_', '-')")


def check_path(path: str) -> None:
    """Paths go into .gitattributes, so no whitespace or pattern characters."""
    if _BAD_PATH.search(path):
        raise DomainError(f"unsupported characters in table path {path!r} "
                          "(no whitespace or * ? [ ] \\ ! # \")")
    if path.startswith(".csvh/") or path.startswith("../") or path.startswith("/"):
        raise DomainError(f"table path must be inside the work tree, outside .csvh: {path}")


@dataclass(frozen=True)
class TableSpec:
    name: str
    path: str                       # posix, relative to the root
    key: tuple[str, ...]
    columns: tuple[str, ...]        # canonical order
    storage: str = "file"
    keep_originals: bool = False

    @property
    def schema(self) -> Schema:
        return Schema(self.columns, self.key)

    def to_json(self) -> dict:
        return {"path": self.path, "key": list(self.key), "columns": list(self.columns),
                "storage": self.storage, "keep_originals": self.keep_originals}

    @classmethod
    def from_json(cls, name: str, d: dict) -> "TableSpec":
        return cls(name, d["path"], tuple(d.get("key", [])), tuple(d["columns"]),
                   d.get("storage", "file"), bool(d.get("keep_originals", False)))

    def constant_changes(self, newer: "TableSpec") -> list[str]:
        """Fixed properties that differ in ``newer`` (empty list if none)."""
        out = []
        if newer.key != self.key:
            out.append(f"key changed from ({', '.join(self.key)}) to ({', '.join(newer.key)})")
        if newer.columns != self.columns:
            out.append("column set changed")
        if newer.storage != self.storage:
            out.append(f"storage changed from {self.storage} to {newer.storage}")
        return out


class Registry:
    def __init__(self, tables: dict[str, TableSpec] | None = None):
        self.tables: dict[str, TableSpec] = dict(tables or {})

    @classmethod
    def from_bytes(cls, data: bytes | None, source: str = "tables.json") -> "Registry":
        if not data:
            return cls()
        try:
            d = json.loads(data)
            if d.get("format") != FORMAT:
                raise DomainError(f"{source}: unsupported format {d.get('format')!r}")
            return cls({n: TableSpec.from_json(n, t) for n, t in d["tables"].items()})
        except (ValueError, KeyError, TypeError, AttributeError) as e:
            raise DomainError(f"{source}: invalid table registry ({e})") from None

    def to_bytes(self) -> bytes:
        d = {"format": FORMAT, "tables": {n: self.tables[n].to_json() for n in sorted(self.tables)}}
        return (json.dumps(d, indent=2, sort_keys=True) + "\n").encode()

    def __bool__(self) -> bool:
        return bool(self.tables)

    def by_path(self, path: str) -> TableSpec | None:
        for t in self.tables.values():
            if t.path == path:
                return t
        return None

    def select(self, name: str | None) -> TableSpec:
        """The named table, or the only table when no name is given."""
        if name is not None:
            if name not in self.tables:
                raise DomainError(f"no table named {name!r}"
                                  + (f" (tables: {', '.join(sorted(self.tables))})"
                                     if self.tables else ""))
            return self.tables[name]
        if len(self.tables) == 1:
            return next(iter(self.tables.values()))
        if not self.tables:
            raise DomainError("no tables yet; add one with 'csvh add <file> --key ...'")
        raise DomainError(f"several tables; choose one with -t ({', '.join(sorted(self.tables))})")

    def add(self, spec: TableSpec) -> None:
        if spec.name in self.tables:
            raise DomainError(f"table {spec.name!r} already exists")
        if self.by_path(spec.path):
            raise DomainError(f"{spec.path} is already table {self.by_path(spec.path).name!r}")
        self.tables[spec.name] = spec

    def replace(self, spec: TableSpec) -> None:
        old = self.tables[spec.name]
        changes = old.constant_changes(spec)
        if changes:
            raise ConstantViolation(f"table {spec.name}: " + "; ".join(changes))
        self.tables[spec.name] = spec

    def remove(self, name: str) -> TableSpec:
        return self.tables.pop(self.select(name).name)
