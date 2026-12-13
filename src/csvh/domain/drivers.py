"""Logic behind the git drivers (the entry layer only adapts git's calling conventions)."""

from __future__ import annotations

import io

from .. import CsvhError
from ..algebra import RowChange, canonicalize, diff_rows
from ..csvio import read_csv
from ..store import canonical_bytes
from .registry import TableSpec
from .repo import Repo


def clean(repo: Repo, path: str, data: bytes) -> tuple[bytes, str | None]:
    """Clean filter: canonical bytes for a table, or the input unchanged plus a warning.

    It never fails, so that ``git status`` keeps working while a table is being
    edited; the pre-commit hook refuses invalid tables.
    """
    try:
        spec = repo.registry().by_path(path)
    except CsvhError as e:
        return data, f"csvh: {e}"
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
    header, rows = read_csv(io.StringIO(data.decode("utf-8-sig"), newline=""), source)
    return canonicalize(spec.schema, header, rows, what=source)


def diff_files(repo: Repo, path: str, old: bytes, new: bytes
               ) -> tuple[TableSpec, list[RowChange]] | None:
    """Diff driver: row changes between two versions of a table file (None if not a table)."""
    spec = repo.registry().by_path(path)
    if spec is None:
        return None
    return spec, list(diff_rows(spec.schema, _rows(spec, old, f"a/{path}"),
                                _rows(spec, new, f"b/{path}")))
