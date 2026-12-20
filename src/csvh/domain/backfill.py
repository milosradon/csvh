"""Backfill manifests: dated snapshot files to add to a table's history (section 5c)."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .. import gitx
from ..algebra import date_format, date_utc
from ..csvio import UTF8, CsvFormatError, normalize_encoding, read_csv_bytes
from .errors import DomainError
from .history import record_dir
from .registry import TableSpec
from .repo import Repo

REQUIRED = ("date", "file")
OPTIONAL = ("table", "label", "encoding")
RESERVED = ("kind",)


@dataclass(frozen=True)
class ManifestEntry:
    line: int              # line in the manifest, for messages
    when: datetime         # UTC
    file: str              # as written in the manifest
    path: Path             # resolved: relative to the manifest's folder
    table: str | None      # None: the -t table, or the only one
    label: str
    encoding: str

    @property
    def as_of(self) -> str:
        return date_format(self.when)


def read_manifest(path: Path, encoding: str = UTF8, source: str | None = None
                  ) -> list[ManifestEntry]:
    """The entries of a manifest, in file order; errors name the line.

    ``encoding`` is the default for the files the manifest lists; its own
    ``encoding`` column overrides it per entry. The manifest itself is UTF-8.
    """
    source = source or str(path)
    try:
        data = path.read_bytes()
    except OSError as e:
        raise DomainError(f"cannot read {source}: {e.strerror}") from None
    header, rows = read_csv_bytes(data, source)
    for c in RESERVED:
        if c in header:
            raise DomainError(f"{source}: the {c!r} column is reserved and not supported "
                              f"yet; every entry is a snapshot")
    unknown = [c for c in header if c not in REQUIRED + OPTIONAL]
    if unknown:
        raise DomainError(f"{source}: unknown column(s): {', '.join(unknown)} "
                          f"(allowed: {', '.join(REQUIRED + OPTIONAL)})")
    missing = [c for c in REQUIRED if c not in header]
    if missing:
        raise DomainError(f"{source}: missing column(s): {', '.join(missing)}")
    idx = {c: header.index(c) for c in header}
    entries = []
    for n, row in enumerate(rows, start=2):
        cell = {c: row[i].strip() for c, i in idx.items()}
        where = f"{source} line {n}"
        try:
            when = date_utc(cell["date"])
        except ValueError as e:
            raise DomainError(f"{where}: {e}") from None
        if not cell["file"]:
            raise DomainError(f"{where}: no file given")
        try:
            enc = normalize_encoding(cell.get("encoding") or encoding)
        except CsvFormatError as e:
            raise DomainError(f"{where}: {e}") from None
        entries.append(ManifestEntry(n, when, cell["file"], path.parent / cell["file"],
                                     cell.get("table") or None, cell.get("label", ""), enc))
    return entries


def applied_deliveries(repo: Repo, spec: TableSpec) -> dict[str, tuple[str, str]]:
    """{as_of: (sha256, record name)} of the table's dated deliveries at HEAD."""
    out: dict[str, tuple[str, str]] = {}
    if not gitx.rev_head(repo.git):
        return out
    for p in gitx.tree_paths(repo.git, "HEAD", record_dir(spec.name)):
        if not p.endswith(".json"):
            continue
        data = repo.objects.blob(f"HEAD:{p}")
        prov = json.loads(data).get("provenance", {}) if data is not None else {}
        if prov.get("as_of"):
            out[prov["as_of"]] = (prov["sha256"], Path(p).name[:-5])
    return out
