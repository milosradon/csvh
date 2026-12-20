"""``.csvh/tables.json``: the tracked registry of tables."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass

from ..algebra import Schema
from .editions import EDITION, require_readable, require_writable
from .errors import ConstantViolation, DomainError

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
    """The tables of one commit (or the work tree), and the edition they are in.

    A registry without a ``tables.json`` is empty and in the current edition.
    """

    def __init__(self, tables: dict[str, TableSpec] | None = None, edition: int = EDITION,
                 source: str = "tables.json"):
        self.tables: dict[str, TableSpec] = dict(tables or {})
        self.edition = edition
        self.source = source

    @classmethod
    def from_bytes(cls, data: bytes | None, source: str = "tables.json") -> "Registry":
        if not data:
            return cls(source=source)
        try:
            d = json.loads(data)
            if not isinstance(d, dict):
                raise TypeError("not a json object")
        except (ValueError, TypeError) as e:
            raise DomainError(f"{source}: invalid table registry ({e})") from None
        edition = require_readable(d.get("edition"), source)
        try:
            tables = {n: TableSpec.from_json(n, t) for n, t in d["tables"].items()}
        except (KeyError, TypeError, AttributeError) as e:
            raise DomainError(f"{source}: invalid table registry ({e})") from None
        return cls(tables, edition, source)

    def to_bytes(self) -> bytes:
        d = {"edition": self.edition,
             "tables": {n: self.tables[n].to_json() for n in sorted(self.tables)}}
        return (json.dumps(d, indent=2, sort_keys=True) + "\n").encode()

    def require_writable(self) -> None:
        """Stop unless this csvh may change a repository in this registry's edition."""
        require_writable(self.edition, self.source)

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
            raise DomainError("no tables yet; create one with 'csvh create <file> --key ... --columns ...'")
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


def merge_registries(base: Registry, ours: Registry, theirs: Registry
                     ) -> tuple[Registry, list[str]]:
    """3-way merge of two registries, table by table.

    Returns the merged registry (in our edition) and the conflicts, one message
    per table that both sides changed differently. Registries of different
    editions are not merged: upgrade the other branch first.
    """
    if ours.edition != theirs.edition:
        raise DomainError(f"cannot merge across editions: ours is edition {ours.edition}, "
                          f"theirs is edition {theirs.edition}; run 'csvh upgrade' on the "
                          "branch with the older edition, then merge again")
    merged: dict[str, TableSpec] = {}
    conflicts = []
    for name in sorted(set(base.tables) | set(ours.tables) | set(theirs.tables)):
        b, o, t = base.tables.get(name), ours.tables.get(name), theirs.tables.get(name)
        if o == t or t == b:
            pick = o
        elif o == b:
            pick = t
        else:
            def what(s):
                return "removed" if s is None else json.dumps(s.to_json(), sort_keys=True)
            conflicts.append(f"table {name}: ours {what(o)}, theirs {what(t)}")
            pick = o
        if pick is not None:
            merged[name] = pick
    paths = {}
    for spec in merged.values():
        if spec.path in paths:
            conflicts.append(f"tables {paths[spec.path]} and {spec.name} "
                             f"both use {spec.path}")
        paths[spec.path] = spec.name
    return Registry(merged, ours.edition, ours.source), conflicts
