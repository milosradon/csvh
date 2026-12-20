"""History plans of tables (docs/plan.md, section 5c): exporting and reading them."""

from __future__ import annotations

from pathlib import Path

from ..algebra import (PLAN_COLUMNS, PlanEntry, date_format, date_utc, plan_commit,
                       plan_delivery)
from ..csvio import CsvFormatError, normalize_encoding, read_csv_bytes
from .deliveries import DeliveryRef, load_record
from .errors import DomainError
from .history import TableState, empty_id, record_dir, table_history
from .registry import TableSpec
from .repo import Repo

PLAN_OPTIONAL = ("label", "encoding")


def plan_history(repo: Repo, spec: TableSpec, rev: str = "HEAD",
                 states: list[TableState] | None = None) -> list[tuple[PlanEntry, str]]:
    """The table's history as (plan entry, commit), in commit order (first-parent).

    One entry per commit that changed the table or added one of its delivery
    records: ``delivery:<id>`` for deliveries, ``commit:<sha>`` for the others
    (hand edits, merges, removing the table). Empty commits, such as the
    table's ``create``, are left out. ``states``: the table's history at rev,
    if the caller has it already.
    """
    out = []
    empty = empty_id(repo, spec)
    for s in states if states is not None else table_history(repo, spec.name, [rev]):
        if s.is_empty(empty):
            continue
        date = date_format(date_utc(s.date))
        if s.delivery:
            ref = DeliveryRef(spec.name, s.delivery, f"{record_dir(spec.name)}/{s.delivery}.json",
                              s.commit)
            record, _ = load_record(repo, ref)
            entry = plan_delivery(date, spec.name, s.delivery, record.provenance.label)
        else:
            entry = plan_commit(date, spec.name, s.commit)
        out.append((entry, s.commit))
    return out


def export_plan(repo: Repo, spec: TableSpec, rev: str = "HEAD") -> list[PlanEntry]:
    """The table's history as plan entries (see plan_history)."""
    return [e for e, _ in plan_history(repo, spec, rev)]


def read_plan(path: Path, source: str | None = None) -> list[PlanEntry]:
    """The entries of a plan file, in file order; dates normalized to UTC.

    Columns: ``date;table;source;action`` and optionally ``label;encoding``.
    Every row's action must be allowed on its source (``PlanEntry.action_error``).
    """
    source = source or str(path)
    try:
        data = path.read_bytes()
    except OSError as e:
        raise DomainError(f"cannot read {source}: {e.strerror}") from None
    header, rows = read_csv_bytes(data, source)
    required = tuple(c for c in PLAN_COLUMNS if c not in PLAN_OPTIONAL)
    if "kind" in header:
        raise DomainError(f"{source}: the 'kind' column is reserved and not supported yet; "
                          f"file entries are snapshots")
    unknown = [c for c in header if c not in PLAN_COLUMNS + PLAN_OPTIONAL]
    if unknown:
        raise DomainError(f"{source}: unknown column(s): {', '.join(unknown)} "
                          f"(allowed: {', '.join(required + PLAN_OPTIONAL)})")
    missing = [c for c in required if c not in header]
    if missing:
        hint = ("; a plan from an older 'history export' gets it with keep on every row"
                if missing == ["action"] else "")
        raise DomainError(f"{source}: missing column(s): {', '.join(missing)}{hint}")
    idx = {c: header.index(c) for c in header}
    out = []
    for n, row in enumerate(rows, start=2):
        cell = {c: row[i].strip() for c, i in idx.items()}
        where = f"{source} line {n}"
        try:
            date = date_format(date_utc(cell["date"]))
        except ValueError as e:
            raise DomainError(f"{where}: {e}") from None
        if not cell["table"] or not cell["source"]:
            raise DomainError(f"{where}: table and source must not be empty")
        enc = cell.get("encoding", "")
        if enc:
            try:
                enc = normalize_encoding(enc)
            except CsvFormatError as e:
                raise DomainError(f"{where}: {e}") from None
        entry = PlanEntry(date, cell["table"], cell["source"], cell.get("label", ""), enc,
                          cell["action"], line=n)
        err = entry.action_error()
        if err:
            raise DomainError(f"{where}: {err}")
        out.append(entry)
    return out
