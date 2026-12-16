"""History plans of tables (docs/plan.md, section 5c): exporting the current history."""

from __future__ import annotations

from ..algebra import PlanEntry, date_format, date_utc, plan_commit, plan_delivery
from .deliveries import DeliveryRef, load_record
from .history import record_dir, table_history
from .registry import TableSpec
from .repo import Repo


def export_plan(repo: Repo, spec: TableSpec, rev: str = "HEAD") -> list[PlanEntry]:
    """The table's history as plan entries, in commit order (first-parent).

    One entry per commit that changed the table or added one of its delivery
    records: ``delivery:<id>`` for deliveries, ``commit:<sha>`` for the others
    (``add``, hand edits, merges, removing the table).
    """
    out = []
    for s in table_history(repo, spec.name, [rev]):
        date = date_format(date_utc(s.date))
        if s.delivery:
            ref = DeliveryRef(spec.name, s.delivery, f"{record_dir(spec.name)}/{s.delivery}.json",
                              s.commit)
            record, _ = load_record(repo, ref)
            out.append(plan_delivery(date, spec.name, s.delivery, record.provenance.label))
        else:
            out.append(plan_commit(date, spec.name, s.commit))
    return out
