"""History of one table, and differences between its states."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from dataclasses import dataclass

from .. import gitx
from ..algebra import (DELETE, INSERT, Hunk, RowChange, Schema, Step, rows_diff,
                       rows_diff_pair_hunks)
from ..store import parse_canonical
from .errors import DomainError
from .repo import DELIVERIES, Repo

WORKING = None  # stands for the working file in diff()


@dataclass(frozen=True)
class TableState:
    """A commit that changed a table (first-parent history)."""

    commit: str
    date: str
    subject: str
    blob: str                  # content id after the commit
    parent_blob: str | None    # content id before (None: table didn't exist)
    path: str
    delivery: str = ""         # delivery record name (phase 4)

    def step(self) -> Step:
        return Step(self.commit, self.date, self.delivery)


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
    if entries and entries[0].parents:
        prev = repo.content_id(name, entries[0].parents[0])
    for e in entries:
        spec = repo.spec_at(name, e.commit)
        blob = repo.objects.object_id(f"{e.commit}:{spec.path}") if spec else None
        # a delivery is an event even when it changed nothing (an identical full copy)
        if blob is not None and (blob != prev or e.commit in delivered):
            out.append(TableState(e.commit, e.date, e.subject, blob, prev, spec.path,
                                  delivered.get(e.commit, "")))
        prev = blob
    return out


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


def steps(repo: Repo, schema: Schema, states: list[TableState]):
    """(Step, changes) for each state, for trace and timeline."""
    for s in states:
        yield s.step(), diff_blobs(repo, schema, s.parent_blob, s.blob, s.path)
