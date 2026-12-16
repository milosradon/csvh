"""Backfill: add the dated snapshots of a manifest to the history (docs/plan.md, 5c)."""

from __future__ import annotations

import hashlib
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from .. import CsvhError
from ..algebra import SNAPSHOT, Provenance, Row, Summary, date_format, delivery_name, rows_diff
from ..csvio import UTF8
from ..domain import (DomainError, ManifestEntry, Repo, TableSpec, applied_deliveries,
                      last_change, read_blob, read_manifest, read_snapshot)
from .common import require_committed_and_clean
from .deliveries import deliver

NEW, APPLIED, DELIVERED = "new", "applied", "delivered"


@dataclass
class BackfillItem:
    entry: ManifestEntry
    spec: TableSpec
    status: str                     # NEW (dry run), APPLIED (already), DELIVERED
    name: str                       # delivery record name
    summary: Summary | None = None  # against the table's previous state; None if APPLIED
    commit: str | None = None
    warnings: list[str] = field(default_factory=list)


def backfill(repo: Repo, manifest: Path, table: str | None = None, *, dry: bool = False,
             encoding: str = UTF8, source: str | None = None) -> list[BackfillItem]:
    """Deliver a manifest's snapshots, oldest first, one dated commit each.

    Every entry is checked before the first commit. Entries already delivered
    (same date and content) are skipped. An entry before its table's last
    commit is refused: inserting into the past comes with ``history rebuild``.
    Returns the items in date order.
    """
    source = source or str(manifest)
    entries = read_manifest(manifest, encoding, source)
    reg = repo.registry(write=True)

    by_table: dict[str, list[ManifestEntry]] = {}
    specs: dict[str, TableSpec] = {}
    seen: dict[tuple[str, str], int] = {}
    for e in entries:
        try:
            spec = reg.select(e.table or table)
        except DomainError as err:
            raise DomainError(f"{source} line {e.line}: {err}") from None
        key = (spec.name, e.as_of)
        if key in seen:
            raise DomainError(f"{source} lines {seen[key]} and {e.line}: two entries for "
                              f"table {spec.name} on {e.as_of}")
        seen[key] = e.line
        specs[spec.name] = spec
        by_table.setdefault(spec.name, []).append(e)

    items: list[BackfillItem] = []
    for name, group in by_table.items():
        items += _check_table(repo, specs[name], sorted(group, key=_order), source)
    items.sort(key=lambda i: _order(i.entry))
    if dry:
        return items

    done = 0
    for item in items:
        if item.status != NEW:
            continue
        e = item.entry
        try:
            p, commit = deliver(repo, item.spec.name, SNAPSHOT, _read(e, source), e.file,
                                label=e.label, encoding=e.encoding, date=e.when)
        except CsvhError as err:
            raise DomainError(
                f"{source} line {e.line}: {err}; {done} earlier "
                f"entr{'y was' if done == 1 else 'ies were'} committed, and running the "
                f"manifest again continues from here") from None
        item.status, item.name, item.commit, item.summary = DELIVERED, p.record.name, commit, \
            p.summary
        done += 1
    return items


def _order(e: ManifestEntry) -> tuple[datetime, int]:
    return e.when, e.line


def _read(e: ManifestEntry, source: str) -> bytes:
    try:
        return e.path.read_bytes()
    except OSError as err:
        raise DomainError(f"{source} line {e.line}: cannot read {e.file}: "
                          f"{err.strerror}") from None


def _check_table(repo: Repo, spec: TableSpec, entries: list[ManifestEntry], source: str
                 ) -> list[BackfillItem]:
    """Check one table's entries (in date order) without writing anything."""
    require_committed_and_clean(repo, spec)
    if repo.has_conflicts(spec):
        raise DomainError(f"table {spec.name} has unresolved merge conflicts")
    applied = applied_deliveries(repo, spec)
    last = last_change(repo, spec)
    now = datetime.now(timezone.utc)
    items: list[BackfillItem] = []
    previous: ManifestEntry | None = None   # the last new entry: the next one's old state
    for e in entries:
        where = f"{source} line {e.line}"
        data = _read(e, source)
        sha = hashlib.sha256(data).hexdigest()
        if e.as_of in applied:
            old_sha, old_name = applied[e.as_of]
            if old_sha != sha:
                raise DomainError(f"{where}: table {spec.name} already has a delivery for "
                                  f"{e.as_of} ({old_name}) with different content")
            items.append(BackfillItem(e, spec, APPLIED, old_name))
            continue
        if e.when > now:
            raise DomainError(f"{where}: {e.as_of} lies in the future")
        if last is not None and e.when < last[0]:
            raise DomainError(
                f"{where}: {e.as_of} lies before the last commit of table {spec.name} "
                f"({date_format(last[0])}, {last[1][:10]}); inserting into the past is not "
                f"supported yet")
        try:
            new, warnings = read_snapshot(spec, data, e.file, e.encoding)
            summary = Summary()
            for c in rows_diff(spec.schema, _old_rows(repo, spec, previous, source), new):
                summary.add(c)
        except CsvhError as err:
            msg = str(err)
            if not msg.startswith(e.file):
                msg = f"{e.file}: {msg}"
            raise DomainError(f"{where}: {msg}") from None
        prov = Provenance(sha, e.file, Provenance.now(), e.label, e.encoding, e.as_of)
        items.append(BackfillItem(e, spec, NEW, delivery_name(prov), summary,
                                  warnings=warnings))
        previous = e
    return items


def _old_rows(repo: Repo, spec: TableSpec, previous: ManifestEntry | None, source: str
              ) -> Iterable[Row]:
    """The state an entry is compared with: the previous new entry, else HEAD."""
    if previous is None:
        return read_blob(repo, spec.schema, repo.content_id(spec.name, "HEAD"),
                         f"HEAD:{spec.path}")
    rows, _ = read_snapshot(spec, _read(previous, source), previous.file, previous.encoding)
    return rows
