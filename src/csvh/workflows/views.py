"""Views of tables and their history: status, show, log, diff, trace, timeline, compare."""

from __future__ import annotations

import io
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path

from .. import CsvhError, gitx
from ..algebra import (PLAN_COLUMNS, Key, Row, RowChange, Summary, history_timeline, history_trace,
                       history_versions, rows_diff_summarize)
from ..csvio import UTF8, decode, parse_line, read_csv
from ..domain import (DELIVERIES, WORKING, Comparison, DeliveryRef, DomainError, Repo,
                      TableSpec, TableState, compare, load_record,
                      RebuildRecord, diff, diff_blobs, empty_id, export_plan,
                      rebuild_records, read_blob, state_at, steps, table_history)


@dataclass
class TableStatus:
    spec: TableSpec
    state: str                    # clean, modified, new, missing, invalid
    summary: Summary | None = None
    detail: str = ""
    conflicts: str = ""            # "", "pending" or "stale" (a leftover conflict file)


def status(repo: Repo) -> list[TableStatus]:
    head = gitx.rev_head(repo.git)
    out = []
    for spec in sorted(repo.registry().tables.values(), key=lambda t: t.name):
        conflicts = ("" if not repo.conflict_file(spec.name).exists()
                     else "pending" if repo.has_conflicts(spec) else "stale")
        store = repo.table_storage(spec)
        if not store.working_exists():
            out.append(TableStatus(spec, "missing", conflicts=conflicts))
            continue
        blob = repo.content_id(spec.name, head) if head else None
        if blob is None:
            out.append(TableStatus(spec, "new", conflicts=conflicts))
            continue
        try:
            s = rows_diff_summarize(diff(repo, spec.name, "HEAD", WORKING))
        except CsvhError as e:
            out.append(TableStatus(spec, "invalid", detail=str(e), conflicts=conflicts))
            continue
        out.append(TableStatus(spec, "clean" if s.empty else "modified", s, conflicts=conflicts))
    return out


def show(repo: Repo, name: str | None, rev: str | None = None, at: str | None = None
         ) -> tuple[TableSpec, str, Iterator[Row]]:
    """The table at a revision (default HEAD) or at a date.

    A date picks the table's last commit at or before it, among the commits that
    changed the table (section 5c).
    """
    spec = repo.registry().select(name)
    if at:
        state = state_at(repo, spec.name, gitx.rev_date_epoch(repo.git, at))
        if state is None or state.blob is None:
            raise DomainError(f"table {spec.name} does not exist at {at}")
        commit = state.commit
    else:
        commit = gitx.rev_resolve(repo.git, rev or "HEAD")
    blob = repo.content_id(spec.name, commit)
    if blob is None:
        raise DomainError(f"table {spec.name} does not exist at {rev or at}")
    return spec, commit, read_blob(repo, spec.schema, blob, f"{commit[:10]}:{spec.path}")


@dataclass
class LogItem:
    state: TableState
    summary: Summary | None
    changes: list[RowChange] | None
    error: str = ""
    kind: str = "hand edit"     # delivery, create, merge or hand edit
    source: tuple[str, str] | None = None   # snapshot --from: (rev as given, commit)
    group: list[str] = field(default_factory=list)   # group commit: the other tables


def log(repo: Repo, name: str | None, revs: list[str], with_changes: bool = False,
        head: int | None = None) -> tuple[TableSpec, list[LogItem], int]:
    """Commits that changed the table, newest first: the latest ``head`` of them (all if
    None), and how many older ones were left out."""
    spec = repo.registry().select(name)
    items = []
    empty = empty_id(repo, spec)
    states = table_history(repo, spec.name, revs)
    omitted = max(0, len(states) - head) if head is not None else 0
    for s in states[omitted:]:
        try:
            ch = diff_blobs(repo, spec.schema, s.parent_blob, s.blob, s.path)
        except CsvhError as e:
            items.append(LogItem(s, None, None, f"invalid content ({e}); see 'csvh check'",
                                 s.kind(empty)))
            continue
        items.append(LogItem(s, rows_diff_summarize(ch), ch if with_changes else None,
                             kind=s.kind(empty), source=_source(repo, spec, s),
                             group=_group(repo, spec, s)))
    return spec, list(reversed(items)), omitted


def _group(repo: Repo, spec: TableSpec, s: TableState) -> list[str]:
    """The other tables whose deliveries the same commit holds (a group commit, 5e)."""
    if not s.delivery:
        return []
    tables = {p.split("/")[-2] for p in gitx.hist_changed_paths(repo.git, s.commit)
              if p.startswith(f"{DELIVERIES}/") and p.endswith(".json")}
    return sorted(tables - {spec.name})


def _source(repo: Repo, spec: TableSpec, s: TableState) -> tuple[str, str] | None:
    """Where a ``snapshot --from`` delivery took the table from, per its record."""
    if not s.delivery:
        return None
    try:
        record, _ = load_record(repo, DeliveryRef(spec.name, s.delivery,
                                                  f"{DELIVERIES}/{spec.name}/{s.delivery}.json",
                                                  s.commit))
    except CsvhError:
        return None
    p = record.provenance
    return (p.filename.rsplit(":", 1)[0], p.from_commit) if p.from_commit else None


def diff_view(repo: Repo, name: str | None, revs: list[str]) -> tuple[TableSpec, list[RowChange]]:
    """No revs: HEAD vs working file; one: rev vs working file; two: rev vs rev."""
    spec = repo.registry().select(name)
    if len(revs) > 2:
        raise DomainError("diff takes at most two revisions")
    a = revs[0] if revs else "HEAD"
    b = revs[1] if len(revs) == 2 else WORKING
    if a is not WORKING:
        gitx.rev_resolve(repo.git, a)
    if b is not WORKING:
        gitx.rev_resolve(repo.git, b)
    return spec, list(diff(repo, spec.name, a, b))


def read_keys(spec: TableSpec, data: bytes, source: str, encoding: str = UTF8
              ) -> tuple[set[Key], list[str]]:
    """The keys listed in a csv file's bytes, and warnings about its encoding."""
    text, warnings = decode(data, source, encoding)
    header, rows = read_csv(io.StringIO(text, newline=""), source)
    missing = [k for k in spec.key if k not in header]
    if missing:
        raise DomainError(f"{source}: key column(s) missing: {', '.join(missing)}")
    idx = [header.index(k) for k in spec.key]
    return {tuple(r[i] for i in idx) for r in rows}, warnings


def parse_key(spec: TableSpec, value: str) -> Key:
    """One ``--key`` value: the key columns' values in key order, as a line of csv."""
    cells = parse_line(value, source="--key")
    if len(cells) != len(spec.key):
        raise DomainError(f"table {spec.name} has key {', '.join(spec.key)}; "
                          f"--key {value!r} gives {len(cells)} value(s)"
                          + (" (separate them with ';')" if len(spec.key) > 1 else ""))
    return cells


def trace_view(repo: Repo, name: str | None, revs: list[str], *,
               keys_file: tuple[bytes, str] | None = None, key_values: list[str] = (),
               encoding: str = UTF8):
    """(spec, events, warnings) for the rows named by ``key_values`` and ``keys_file``.

    ``keys_file`` is (bytes, source name) of a csv with the key columns.
    """
    spec = repo.registry().select(name)
    if keys_file is None and not key_values:
        raise DomainError("trace needs --key or --file")
    keys, warnings = (read_keys(spec, *keys_file, encoding) if keys_file is not None
                      else (set(), []))
    keys |= {parse_key(spec, v) for v in key_values}
    states = table_history(repo, spec.name, revs)
    return (spec, list(history_trace(spec.schema, steps(repo, spec.schema, states), keys)),
            warnings)


def timeline_view(repo: Repo, name: str | None, revs: list[str]):
    spec = repo.registry().select(name)
    states = table_history(repo, spec.name, revs)
    versions = history_versions(spec.schema, steps(repo, spec.schema, states, from_start=True))
    header, rows = history_timeline(spec.schema, versions)
    return spec, header, rows


def history_rebuilds(repo: Repo) -> list[RebuildRecord]:
    """The rebuild records on the current branch, oldest first (section 5c, step 8)."""
    return rebuild_records(repo, "HEAD")


def history_export(repo: Repo, name: str | None = None
                   ) -> tuple[tuple[str, ...], list[tuple[str, ...]]]:
    """The history of one table, or of all tables (by name), as a plan (section 5c)."""
    reg = repo.registry()
    specs = [reg.select(name)] if name else [reg.tables[n] for n in sorted(reg.tables)]
    return PLAN_COLUMNS, [e.row() for spec in specs for e in export_plan(repo, spec)]


def compare_view(repo: Repo, name: str | None, rev_a: str, rev_b: str
                 ) -> tuple[TableSpec, Comparison]:
    spec = repo.registry().select(name)
    return spec, compare(repo, spec.name, rev_a, rev_b)
