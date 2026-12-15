"""Logic behind the git drivers (the entry layer only adapts git's calling conventions)."""

from __future__ import annotations

import io
from dataclasses import dataclass, field
from pathlib import Path

from .. import CsvhError, gitx
from ..algebra import (Conflict, RowChange, rows_canonicalize, rows_diff, rows_merge,
                       rows_merge_conflict_table)
from ..csvio import CsvFormatError, read_csv, to_bytes
from ..store import canonical_bytes, parse_canonical
from .checks import blob_problem
from .errors import EditionError
from .registry import TableSpec
from .repo import Repo


def clean(repo: Repo, path: str, data: bytes) -> tuple[bytes, str | None]:
    """Clean filter: canonical bytes for a table, or the input unchanged plus a warning.

    It never fails, so that ``git status`` keeps working while a table is being
    edited; the pre-commit hook refuses invalid tables.
    """
    try:
        spec = repo.registry(write=True).by_path(path)
    except CsvhError as e:
        return data, f"csvh: {e}\ncsvh: {path} staged unchanged"
    if spec is None:
        return data, None
    try:
        return canonical_bytes(spec.schema, data, path), None
    except CsvhError as e:
        return data, (f"csvh: {path}: {e}\n"
                      "csvh: staged unchanged; the commit will be refused until this is fixed")


def _rows(spec: TableSpec, data: bytes, source: str):
    if not data:
        return iter(())
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise CsvFormatError(f"{source}: not valid UTF-8") from None
    header, rows = read_csv(io.StringIO(text, newline=""), source)
    return rows_canonicalize(spec.schema, header, rows, what=source)


def diff_files(repo: Repo, path: str, old: bytes, new: bytes
               ) -> tuple[TableSpec, list[RowChange]] | None:
    """Diff driver: row changes between two versions of a table file (None if not a table)."""
    spec = repo.registry().by_path(path)
    if spec is None:
        return None
    return spec, list(rows_diff(spec.schema, _rows(spec, old, f"a/{path}"),
                                _rows(spec, new, f"b/{path}")))


@dataclass
class MergeResult:
    data: bytes                       # the merged file (%A)
    spec: TableSpec | None            # None: not a table, merged as text
    how: str                          # "lines" (git merge-file), "keys" (rows_merge), "text"
    conflicts: list[Conflict] = field(default_factory=list)
    text_conflicts: int = 0           # conflict markers left by a text merge
    error: str = ""                   # why a table was merged as text

    @property
    def clean(self) -> bool:
        return not self.conflicts and not self.text_conflicts


def merge_files(repo: Repo, path: str, base: Path, ours: Path, theirs: Path) -> MergeResult:
    """Merge driver: git merge-file first; if that conflicts, the key-aware merge.

    A table that can't be read as a table (e.g. its schema differs between the
    sides) is merged as text, leaving git's conflict markers.
    """
    data, n = gitx.git_merge_file(repo.git, str(ours), str(base), str(theirs))
    try:
        spec = repo.registry(write=True).by_path(path)
    except EditionError:
        raise                                   # never merge a table csvh can't write
    except CsvhError as e:
        return MergeResult(data, None, "text", text_conflicts=n, error=str(e))
    if spec is None:
        return MergeResult(data, None, "text", text_conflicts=n)
    if n == 0 and blob_problem(spec.schema, data, path) is None:
        return MergeResult(data, spec, "lines")
    try:
        def rows(p: Path, side: str):
            b = p.read_bytes()
            return iter(()) if not b else parse_canonical(spec.schema, b, f"{side} {path}")
        conflicts: list[Conflict] = []
        merged = to_bytes(spec.columns, list(rows_merge(
            spec.schema, rows(base, "base"), rows(ours, "ours"), rows(theirs, "theirs"),
            conflicts)))
    except CsvhError as e:
        return MergeResult(data, spec, "text", text_conflicts=max(n, 1), error=str(e))
    return MergeResult(merged, spec, "keys", conflicts)


def write_conflicts(repo: Repo, spec: TableSpec, conflicts: list[Conflict]) -> Path:
    """Write .csvh/conflicts/<table>.csv (ignored by git)."""
    header, rows = rows_merge_conflict_table(spec.schema, conflicts)
    p = repo.conflict_file(spec.name)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(to_bytes(header, rows))
    return p
