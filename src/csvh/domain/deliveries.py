"""Deliveries: applying incoming files to a table, and their delivery records."""

from __future__ import annotations

import hashlib
import io
import json
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from itertools import zip_longest
from pathlib import Path

from .. import CsvhError, gitx
from ..algebra import (PATCH, SNAPSHOT, ApplyStats, DeliveryRecord, KeyCollector, Provenance,
                       Row, RowChange, Summary, changeset_apply, changeset_read,
                       delivery_rebuild, delivery_record, delivery_snapshot_record, rows_diff,
                       rows_diff_to_changeset, snapshot_read)
from ..csvio import (UTF8, decode, format_line, normalize_encoding, read_csv, read_csv_bytes,
                     to_bytes)
from .errors import DomainError
from .history import read_blob, record_dir
from .registry import TableSpec
from .repo import DELIVERIES, ORIGINALS, Repo
ROW_COMMANDS = ("insert", "update", "upsert", "delete")
COMMANDS = ("apply", *ROW_COMMANDS, SNAPSHOT)
OP_COLUMN = "_op"


@dataclass
class Prepared:
    """A delivery computed against HEAD, not yet written."""

    spec: TableSpec
    record: DeliveryRecord
    keys_file: tuple[tuple[str, ...], list[Row]] | None
    summary: Summary
    changes: list[RowChange] = field(default_factory=list)   # only if requested
    new_table: Path | None = None                             # temp file with the new state
    original: bytes = b""
    warnings: list[str] = field(default_factory=list)          # about the encoding


def _decode(data: bytes, source: str, encoding: str
            ) -> tuple[tuple[str, ...], Iterator[Row], list[str]]:
    text, warnings = decode(data, source, encoding)
    header, rows = read_csv(io.StringIO(text, newline=""), source)
    return header, rows, warnings


def _tee_to_file(rows: Iterable[Row], header: tuple[str, ...], path: Path | None
                 ) -> Iterator[Row]:
    """Pass rows through, writing them as canonical csv to path (if given)."""
    if path is None:
        yield from rows
        return
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(format_line(header) + "\n")
        for r in rows:
            f.write(format_line(r) + "\n")
            yield r


def read_snapshot(spec: TableSpec, data: bytes, filename: str, encoding: str = UTF8
                  ) -> tuple[Iterator[Row], list[str]]:
    """A snapshot file as the table's canonical rows, checked like a snapshot delivery.

    The rows are lazy: errors in the file are raised while they are read.
    Returns the rows and the warnings about the encoding.
    """
    header, rows, warnings = _decode(data, filename, normalize_encoding(encoding))
    return snapshot_read(spec.schema, header, rows, op_column=OP_COLUMN,
                         source=filename), warnings


def snapshot_source(repo: Repo, spec: TableSpec, rev: str) -> tuple[bytes, str, str]:
    """``snapshot --from REV``: (the table's canonical bytes at rev, file name, commit id)."""
    commit = gitx.rev_resolve(repo.git, rev)
    other = repo.spec_at(spec.name, commit)
    if other is None:
        raise DomainError(f"table {spec.name} doesn't exist at {rev}")
    changes = spec.constant_changes(other)
    if changes:
        raise DomainError(f"table {spec.name} is defined differently at {rev}: "
                          f"{'; '.join(changes)}")
    blob = repo.content_id(spec.name, commit)
    data = repo.objects.blob(blob) if blob else None
    if data is None:
        raise DomainError(f"table {spec.name} has no file at {rev} ({other.path})")
    return data, f"{rev}:{other.path}", commit


def prepare(repo: Repo, spec: TableSpec, command: str, data: bytes, filename: str,
            label: str = "", collect_changes: bool = False, write_to: Path | None = None,
            encoding: str = UTF8, as_of: str = "", from_commit: str = "") -> Prepared:
    """Apply a delivered file to the table's HEAD state.

    The new state is streamed into ``write_to`` (if given); nothing in the
    repository changes. Errors in the delivered file are raised here.
    ``encoding`` is the delivered file's; the table is always UTF-8. ``as_of``
    (UTC ISO 8601) is the date the data is from, if given. ``from_commit``:
    the commit a ``snapshot --from`` took the table from.
    """
    if command not in COMMANDS:
        raise DomainError(f"unknown delivery command: {command}")
    schema = spec.schema
    head = gitx.rev_head(repo.git)
    blob = repo.content_id(spec.name, head) if head else None
    if blob is None:
        raise DomainError(f"table {spec.name} is not committed yet")
    old = read_blob(repo, schema, blob, f"HEAD:{spec.path}")
    encoding = normalize_encoding(encoding)
    header, rows, warnings = _decode(data, filename, encoding)
    prov = Provenance(hashlib.sha256(data).hexdigest(), filename, Provenance.now(), label,
                      encoding, as_of, from_commit)

    changes: list[RowChange] = []
    summary = Summary()

    def on_change(c: RowChange) -> None:
        summary.add(c)
        if collect_changes:
            changes.append(c)

    if command == SNAPSHOT:
        new = _tee_to_file(snapshot_read(schema, header, rows, op_column=OP_COLUMN,
                                         source=filename), schema.columns, write_to)
        for c in rows_diff(schema, old, new):
            on_change(c)
        return Prepared(spec, delivery_snapshot_record(prov), None, summary, changes,
                        write_to, data, warnings)

    cs = changeset_read(schema, header, rows, op_column=OP_COLUMN, source=filename,
                        forced_op=None if command == "apply" else command)
    stats, keys = ApplyStats(), KeyCollector()
    new = _tee_to_file(changeset_apply(old, cs, stats=stats, on_change=on_change, on_key=keys),
                       schema.columns, write_to)
    for _ in new:
        pass
    record, keys_file = delivery_record(command, cs, stats, prov, keys, OP_COLUMN)
    return Prepared(spec, record, keys_file, summary, changes, write_to, data, warnings)


def record_bytes(record: DeliveryRecord) -> bytes:
    """The record file's content."""
    return (json.dumps(record.to_json(), indent=2, sort_keys=True) + "\n").encode()


def record_files(repo: Repo, p: Prepared) -> dict[str, bytes]:
    """Files to commit with a delivery: {path relative to root: bytes}."""
    d = record_dir(p.spec.name)
    name = p.record.name
    n = 2
    while (repo.root / d / f"{name}.json").exists():
        name = f"{p.record.name}-{n}"
        n += 1
    files = {f"{d}/{name}.json": record_bytes(p.record)}
    if p.keys_file is not None:
        files[f"{d}/{name}.keys.csv"] = to_bytes(*p.keys_file)
    if p.spec.keep_originals:
        files[f"{ORIGINALS}/{p.spec.name}/{name}.csv"] = p.original
    return files


# ---- reading delivery records back ---------------------------------------------------

@dataclass(frozen=True)
class DeliveryRef:
    table: str
    name: str          # record name (file name without .json)
    path: str          # path of the .json record
    commit: str        # commit that added it


def find_delivery(repo: Repo, ident: str, rev: str = "HEAD") -> DeliveryRef:
    """A delivery record by name or unique name prefix."""
    paths = [p for p in gitx.tree_paths(repo.git, rev, DELIVERIES) if p.endswith(".json")]
    hits = [p for p in paths if Path(p).name[:-5] == ident] or \
           [p for p in paths if Path(p).name.startswith(ident)]
    if not hits:
        raise DomainError(f"no delivery {ident!r}")
    if len(hits) > 1:
        raise DomainError(f"{ident!r} is ambiguous: " +
                          ", ".join(Path(p).name[:-5] for p in hits[:5]))
    path = hits[0]
    commit = gitx.hist_adding_commit(repo.git, path, rev)
    if commit is None:
        raise DomainError(f"cannot find the commit that added {path}")
    return DeliveryRef(Path(path).parent.name, Path(path).name[:-5], path, commit)


def load_record(repo: Repo, ref: DeliveryRef) -> tuple[DeliveryRecord, tuple | None]:
    data = repo.objects.blob(f"{ref.commit}:{ref.path}")
    if data is None:
        raise DomainError(f"missing {ref.path} at {ref.commit[:10]}")
    record = DeliveryRecord.from_json(json.loads(data))
    keys = repo.objects.blob(f"{ref.commit}:{ref.path[:-5]}.keys.csv")
    return record, (read_csv_bytes(keys, f"{ref.name}.keys.csv") if keys is not None else None)


def delivered(repo: Repo, ref: DeliveryRef) -> tuple[TableSpec, tuple[str, ...], Iterator[Row]]:
    """Rebuild the delivered change set (or snapshot) of a delivery.

    A patch delivered its effective change set: its commit against its parent,
    with ``_op`` insert, update or delete.
    """
    spec = repo.spec_at(ref.table, ref.commit)
    if spec is None:
        raise DomainError(f"table {ref.table} is not registered at {ref.commit[:10]}")
    record, keys = load_record(repo, ref)
    blob = repo.content_id(ref.table, ref.commit)
    rows = read_blob(repo, spec.schema, blob, f"{ref.commit[:10]}:{spec.path}")
    if record.is_patch:
        parents = gitx.obj_commit_read(repo.git, ref.commit).parents
        old_blob = repo.content_id(ref.table, parents[0]) if parents else None
        old = read_blob(repo, spec.schema, old_blob, f"{ref.commit[:10]}^:{spec.path}") \
            if old_blob else iter(())
        header, out = rows_diff_to_changeset(spec.schema, rows_diff(spec.schema, old, rows),
                                             OP_COLUMN)
        return spec, header, out
    header, out = delivery_rebuild(spec.schema, record, rows, keys, OP_COLUMN)
    return spec, header, out


def verify(repo: Repo, ref: DeliveryRef, parent: str | None) -> str | None:
    """Replay a delivery on its parent; why it doesn't reproduce the commit, or None."""
    try:
        spec, header, rows = delivered(repo, ref)
        record, _ = load_record(repo, ref)
        if parent is None:
            return "a delivery needs a parent commit"
        old_blob = repo.content_id(ref.table, parent)
        if old_blob is None:
            return "the table didn't exist before this delivery"
        old = read_blob(repo, spec.schema, old_blob, f"{parent[:10]}:{spec.path}")
        if record.is_snapshot:
            replayed: Iterable[Row] = rows
        else:
            cs = changeset_read(spec.schema, header, rows, op_column=OP_COLUMN,
                                forced_op=None if record.command in ("apply", PATCH)
                                else record.command)
            replayed = changeset_apply(old, cs)
        new = read_blob(repo, spec.schema, repo.content_id(ref.table, ref.commit),
                        f"{ref.commit[:10]}:{spec.path}")
        for a, b in zip_longest(replayed, new):
            if a != b:
                return "replaying the delivery doesn't reproduce the committed table"
        if spec.keep_originals:
            orig = repo.objects.blob(f"{ref.commit}:{ORIGINALS}/{ref.table}/{ref.name}.csv")
            if orig is not None and hashlib.sha256(orig).hexdigest() != record.provenance.sha256:
                return "the stored original doesn't match the recorded hash"
        source = record.provenance.from_commit
        if source and gitx.rev_is_commit(repo.git, source):
            blob = repo.content_id(ref.table, source)
            data = repo.objects.blob(blob) if blob else None
            if data is None or hashlib.sha256(data).hexdigest() != record.provenance.sha256:
                return (f"the table at {source[:10]}, which it was taken from, doesn't match "
                        f"the recorded hash")
    except CsvhError as e:
        return str(e)
    return None
