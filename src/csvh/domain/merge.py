"""``csvh merge``: the other branch's entries, and the guard against plain merges
(docs/plan.md, section 5d).

A merge is the union of two plans. The other branch's own entries since the
fork point (its deliveries and the other commits that changed a table) are
returned as ``Foreign`` entries, which the rebuild engine places by date and
replays on this branch's first-parent line.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

from .. import gitx
from ..algebra import date_format, date_utc, plan_commit, plan_delivery
from .deliveries import DeliveryRef, load_record
from .errors import DomainError
from .history import empty_id, last_change, record_dir, table_history
from .rebuild import Foreign
from .registry import Registry, TableSpec
from .repo import (ATTRIBUTES, ATTRIBUTES_ATTRIBUTE, DELIVERIES, GITIGNORE, REGISTRY_ATTRIBUTE,
                   TABLES, Repo, attribute_line)


@dataclass
class NewTable:
    """A table the other branch defines and this one doesn't."""

    spec: TableSpec
    create: str                     # its create commit on the other branch


@dataclass
class MergeSide:
    """What the other branch brings (section 5d, step 2)."""

    head: str
    other: str
    fork: str
    foreign: list[Foreign] = field(default_factory=list)       # oldest first
    skipped: list[Foreign] = field(default_factory=list)       # deliveries already here
    new_tables: list[NewTable] = field(default_factory=list)
    # foreign entries dated before their table's last commit here: they need --clone
    past: list[tuple[Foreign, datetime]] = field(default_factory=list)


def merge_side(repo: Repo, head: str, other: str, rev: str) -> MergeSide:
    """The entries of ``other`` (named ``rev`` in messages) that ``head`` lacks."""
    fork = gitx.rev_merge_base(repo.git, head, other)
    if fork is None:
        raise DomainError(f"{rev} and this branch share no history")
    reg_head, reg_other, reg_fork = (repo.registry_at(c) for c in (head, other, fork))
    if reg_other.tables and reg_head.tables and reg_head.edition != reg_other.edition:
        raise DomainError(f"cannot merge across editions: this branch is edition "
                          f"{reg_head.edition}, {rev} is edition {reg_other.edition}; run "
                          f"'csvh upgrade' on the branch with the older edition first")
    side = MergeSide(head, other, fork)
    for name in sorted(reg_fork.tables.keys() - reg_other.tables.keys()):
        if name in reg_head.tables:
            raise DomainError(f"{rev} removes table {name}; that can't be merged yet")
    for name, ospec in sorted(reg_other.tables.items()):
        hspec, fspec = reg_head.tables.get(name), reg_fork.tables.get(name)
        if fspec is not None and fspec != ospec:
            raise DomainError(f"{rev} moves or redefines table {name}; that can't be merged "
                              f"yet")
        if hspec is None and fspec is not None:
            raise DomainError(f"table {name} was removed on this branch and changed on {rev}")
        if hspec is not None and hspec.constant_changes(ospec):
            raise DomainError(f"table {name} is defined differently on {rev}: "
                              f"{'; '.join(hspec.constant_changes(ospec))}")
        entries = _entries(repo, ospec, head, other, side, new=hspec is None)
        if hspec is not None and entries:
            last = last_change(repo, hspec)
            for f in entries:
                if last is not None and date_utc(f.entry.date) < last[0]:
                    side.past.append((f, last[0]))
        side.foreign += entries
    side.foreign.sort(key=lambda f: date_utc(f.entry.date))     # stable: branch order on ties
    return side


def _entries(repo: Repo, spec: TableSpec, head: str, other: str, side: MergeSide, new: bool
             ) -> list[Foreign]:
    """One table's entries on other's first-parent line that head doesn't have."""
    out: list[Foreign] = []
    empty = empty_id(repo, spec)
    for s in table_history(repo, spec.name, [f"{head}..{other}"]):
        if s.is_empty(empty):
            if new and s.kind(empty) == "create" and \
                    not any(t.spec.name == spec.name for t in side.new_tables):
                side.new_tables.append(NewTable(spec, s.commit))
            continue
        date = date_format(date_utc(s.date))
        if s.delivery:
            ref = DeliveryRef(spec.name, s.delivery, f"{record_dir(spec.name)}/{s.delivery}.json",
                              s.commit)
            record, _ = load_record(repo, ref)
            f = Foreign(plan_delivery(date, spec.name, s.delivery, record.provenance.label),
                        s.commit)
            if repo.objects.object_id(f"{head}:{ref.path}") is not None:
                mine, _ = load_record(repo, DeliveryRef(spec.name, s.delivery, ref.path, head))
                if mine.provenance.sha256 != record.provenance.sha256:
                    raise DomainError(f"delivery {s.delivery} of table {spec.name} exists on "
                                      f"both branches with different content")
                side.skipped.append(f)
                continue
            out.append(f)
        elif s.blob is None:
            raise DomainError(f"{s.commit[:10]} ({s.subject}) removes table {spec.name}; that "
                              f"can't be merged yet")
        else:
            out.append(Foreign(plan_commit(date, spec.name, s.commit), s.commit))
    if new and not any(t.spec.name == spec.name for t in side.new_tables):
        raise DomainError(f"table {spec.name} of the other branch has no create commit since "
                          f"the fork point")
    return out


def replay_create(repo: Repo, table: NewTable, parent: str) -> str:
    """A table's create commit of the other branch, replayed on ``parent``; returns it."""
    git, spec = repo.git, table.spec
    reg = repo.registry_at(parent)
    if repo.objects.object_id(f"{parent}:{spec.path}") is not None:
        raise DomainError(f"{spec.path} exists on this branch; table {spec.name} of the other "
                          f"branch can't be created there")
    reg = Registry(dict(reg.tables), reg.edition, reg.source)
    reg.add(spec)
    attrs = (repo.objects.blob(f"{parent}:{ATTRIBUTES}") or b"").decode().splitlines()
    attrs += [a for a in (ATTRIBUTES_ATTRIBUTE, REGISTRY_ATTRIBUTE, attribute_line(spec.path))
              if a not in attrs]
    changes = {
        TABLES: gitx.obj_blob_write(git, reg.to_bytes()),
        ATTRIBUTES: gitx.obj_blob_write(git, "".join(f"{a}\n" for a in attrs).encode()),
        spec.path: repo.objects.object_id(f"{table.create}:{spec.path}"),
    }
    if repo.objects.object_id(f"{parent}:{GITIGNORE}") is None:
        changes[GITIGNORE] = repo.objects.object_id(f"{table.create}:{GITIGNORE}")
    info = gitx.obj_commit_read(git, table.create)
    tree = gitx.obj_tree_edit(git, parent, changes)
    return gitx.obj_commit_write(git, tree, (parent,), info.message, info.author, info.committer)


def merge_missing(repo: Repo, first: str, second: str) -> list[tuple[str, str, str]]:
    """Deliveries a merge of ``second`` into ``first`` would leave off the first-parent line.

    These are the delivery records added on second's first-parent line since
    the fork point that first's tree doesn't hold: (table, delivery, commit).
    """
    added = gitx.hist_added_paths(repo.git, [f"{first}..{second}"], DELIVERIES)
    out = []
    for commit, paths in added.items():
        for p in paths:
            if p.endswith(".json") and repo.objects.object_id(f"{first}:{p}") is None:
                out.append((p.split("/")[-2], p.split("/")[-1][:-5], commit))
    return sorted(out)
