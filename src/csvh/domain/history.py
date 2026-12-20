"""History of one table, and differences between its states."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from .. import gitx
from ..algebra import (DELETE, INSERT, Hunk, RowChange, Schema, Step, date_format, date_utc,
                       rows_diff, rows_diff_pair_hunks)
from ..csvio import to_bytes
from ..store import parse_canonical
from .errors import DomainError
from .registry import TableSpec
from .repo import DELIVERIES, Repo

WORKING = None  # stands for the working file in diff()


@dataclass(frozen=True)
class TableState:
    """A commit that changed a table (first-parent history)."""

    commit: str
    date: str
    subject: str
    blob: str | None           # content id after the commit (None: the file was removed)
    parent_blob: str | None    # content id before (None: table didn't exist)
    path: str
    delivery: str = ""         # delivery record name (phase 4)
    merge: bool = False        # a merge commit (more than one parent)

    def step(self) -> Step:
        return Step(self.commit, self.date, self.delivery)

    def is_empty(self, empty: str) -> bool:
        """An empty commit of the table: no rows before and after, no delivery.

        ``empty`` is the table's empty content id (``empty_id``). Empty commits,
        such as a table's ``create``, don't count for its dates (section 5c).
        """
        return not self.delivery and self.blob in (None, empty) \
            and self.parent_blob in (None, empty)

    def kind(self, empty: str) -> str:
        """``delivery``, ``create`` (the table appears without rows), ``merge`` (a merge
        commit that changed the table) or ``hand edit`` (rows changed without a
        delivery record, docs/plan.md 5e)."""
        if self.delivery:
            return "delivery"
        if self.parent_blob is None and self.blob == empty:
            return "create"
        return "merge" if self.merge else "hand edit"


def empty_id(repo: Repo, spec: TableSpec) -> str:
    """The content id of the table without rows: its header line."""
    return gitx.obj_blob_id(repo.git, to_bytes(spec.columns, []))


def record_dir(table: str) -> str:
    return f"{DELIVERIES}/{table}"


def deliveries_by_commit(repo: Repo, table: str, revs: list[str], first_parent: bool = True
                         ) -> dict[str, str]:
    """{commit: delivery name} for commits in revs that added a record for the table."""
    out = {}
    added = gitx.hist_added_paths(repo.git, revs, record_dir(table), first_parent)
    for commit, paths in added.items():
        names = [Path(p).name[:-5] for p in paths if p.endswith(".json")]
        if names:
            out[commit] = names[0]
    return out


def table_history(repo: Repo, name: str, revs: list[str]) -> list[TableState]:
    """Commits in ``revs`` (git log syntax) that changed the table, oldest first."""
    entries = gitx.git_log(repo.git, *(revs or ["HEAD"]))
    delivered = deliveries_by_commit(repo, name, revs)
    out: list[TableState] = []
    prev: str | None = None
    prev_path = ""
    if entries and entries[0].parents:
        prev = repo.content_id(name, entries[0].parents[0])
        prev_spec = repo.spec_at(name, entries[0].parents[0])
        prev_path = prev_spec.path if prev_spec else ""
    for e in entries:
        spec = repo.spec_at(name, e.commit)
        blob = repo.objects.object_id(f"{e.commit}:{spec.path}") if spec else None
        if blob is None:
            if prev is not None:   # the file was removed: its rows end here
                out.append(TableState(e.commit, e.date, e.subject, None, prev, prev_path,
                                      merge=len(e.parents) > 1))
        # a delivery is an event even when it changed nothing (an identical full copy)
        elif blob != prev or e.commit in delivered:
            out.append(TableState(e.commit, e.date, e.subject, blob, prev, spec.path,
                                  delivered.get(e.commit, ""), len(e.parents) > 1))
        prev = blob
        if spec is not None:
            prev_path = spec.path
    return out


def state_at(repo: Repo, name: str, epoch: int, rev: str = "HEAD") -> TableState | None:
    """The table's last state at or before a Unix time, among the commits that changed it.

    Unrelated commits are not considered: they may carry any date (section 5c).
    """
    found = None
    for s in table_history(repo, name, [rev]):
        if date_utc(s.date).timestamp() <= epoch:
            found = s
    return found


def last_change(repo: Repo, spec: TableSpec) -> tuple[datetime, str] | None:
    """(date, commit) of the table's last first-parent commit: one that changed
    its file or added one of its delivery records. Unrelated commits and the
    table's empty commits (``TableState.is_empty``) don't count."""
    if not gitx.rev_head(repo.git):
        return None
    last = gitx.hist_last_touching(repo.git, "HEAD", spec.path, record_dir(spec.name))
    if last is None:
        return None
    empty = empty_id(repo, spec)
    if repo.content_id(spec.name, last.commit) == empty:   # rare: look closer
        states = [s for s in table_history(repo, spec.name, ["HEAD"]) if not s.is_empty(empty)]
        if not states:
            return None
        return date_utc(states[-1].date), states[-1].commit
    return date_utc(last.date), last.commit


def require_date(repo: Repo, spec: TableSpec | None, when: datetime, what: str = "--date"
                 ) -> None:
    """A dated delivery: not in the future, and not before the table's last commit.

    Dates increase per table (section 5c); ``spec`` None checks only the future.
    """
    if when > datetime.now(timezone.utc):
        raise DomainError(f"{what} {date_format(when)} lies in the future")
    last = last_change(repo, spec) if spec is not None else None
    if last is not None and when < last[0]:
        raise DomainError(
            f"{what} {date_format(when)} lies before the last commit of table {spec.name} "
            f"({date_format(last[0])}, {last[1][:10]}); a table's dates must keep "
            f"increasing, and inserting into its past is not supported yet")


def read_blob(repo: Repo, schema: Schema, blob: str, source: str) -> Iterator:
    data = repo.objects.blob(blob)
    if data is None:
        raise DomainError(f"missing object {blob}")
    return parse_canonical(schema, data, source)


def diff_blobs(repo: Repo, schema: Schema, old: str | None, new: str | None,
               source: str = "table") -> list[RowChange]:
    """Row changes between two canonical blobs, from git's line diff."""
    if old == new:
        return []
    if old is None or new is None:
        blob, op = (new, INSERT) if old is None else (old, DELETE)
        rows = read_blob(repo, schema, blob, source)  # type: ignore[arg-type]
        return [RowChange(op, schema.key_of(r), None if op == INSERT else r,
                          r if op == INSERT else None) for r in rows]
    hunks = [Hunk(h.old_start, h.removed, h.new_start, h.added)
             for h in gitx.diff_hunks(repo.git, old, new)]
    return rows_diff_pair_hunks(schema, hunks, source)


def diff(repo: Repo, name: str, a: str | None, b: str | None) -> list[RowChange] | Iterator[RowChange]:
    """Changes from state a to b; a revision, or WORKING for the working file."""
    spec = repo.registry().select(name)
    schema = spec.schema
    if a is not WORKING and b is not WORKING:
        return diff_blobs(repo, schema, repo.content_id(name, a), repo.content_id(name, b),
                          spec.path)

    def state(rev):
        if rev is WORKING:
            return repo.table_storage(spec).read_working()
        blob = repo.content_id(name, rev)
        if blob is None:
            return iter(())
        return read_blob(repo, schema, blob, f"{rev}:{spec.path}")

    return rows_diff(schema, state(a), state(b))


def steps(repo: Repo, schema: Schema, states: list[TableState], from_start: bool = False):
    """(Step, changes) for each state, for trace and timeline.

    With ``from_start``, a range that begins after the table existed starts
    with a step at the commit before its first state, inserting the rows the
    table had there: the row versions open at the start of the range begin
    at that commit (row versions need a start; a trace doesn't).
    """
    if from_start and states and states[0].parent_blob is not None:
        first = states[0]
        start = gitx.git_log(repo.git, "-1", f"{first.commit}^")[0]
        yield (Step(start.commit, start.date),
               diff_blobs(repo, schema, None, first.parent_blob, first.path))
    for s in states:
        yield s.step(), diff_blobs(repo, schema, s.parent_blob, s.blob, s.path)
