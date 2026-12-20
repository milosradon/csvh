"""Rebuilding a history from a plan (docs/plan.md, section 5c).

The engine writes new commits into the repository's object database and moves
no ref: the caller decides where the new tip goes (a fresh clone). Only the
first-parent line of HEAD is rewritten; second parents of merges stay.

Per table of the plan:
- every commit of the table has its row; a delivery is dropped only by the
  action ``drop``, never by a missing row;
- commits that aren't deliveries (``commit:``) are anchors: they stay where
  they are and can't be dropped;
- the largest set of entries whose order still fits the plan keeps its place
  (``plan_keep``), so an unchanged plan rewrites nothing;
- every other entry (a new snapshot file, a moved delivery) goes directly
  before the table's next kept commit, or at the tip.
From the first change on, every commit is rewritten; its table content is
replayed (``algebra.replay``) and the delivery records follow. Every replayed
delivery reports its overrides (``algebra.overrides``): what it sets back of
the rewrite before it. A delivery with the action ``patch`` is replayed as a
patch (its commit merged per cell) and gets a patch record; a snapshot taken
with ``snapshot --from`` that has overrides needs the action ``patch`` or
``snapshot`` (docs/plan.md, 5e). A group commit (``csvh group-commit``: patches
of several tables) stays one commit: its rows in the plan share date and
action, and when it moves, or comes from another branch, its parts are
inserted together.

``csvh merge`` (section 5d) adds *foreign* entries: deliveries and hand edits
of another branch. They are placed like new entries and replayed from their
own commits.
"""

from __future__ import annotations

import dataclasses
import hashlib
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from .. import CsvhError, gitx
from ..algebra import (DROP, KEEP, PATCH_ACTION, SNAPSHOT_ACTION, DeliveryRecord, DeliveryReplay, Override, OverrideCount, PlanEntry,
                       Provenance, ReplayError, Row, Summary, date_format, date_utc,
                       delivery_as_patch, delivery_name, delivery_rebuild, rows_overrides,
                       delivery_snapshot_record, plan_keep, replay_edit, rows_diff)
from ..csvio import UTF8, to_bytes
from ..gitx import Ident, LogEntry
from .deliveries import DeliveryRef, load_record, read_snapshot, record_bytes
from .errors import DomainError
from .history import read_blob, record_dir, table_history
from .plan import plan_history
from .registry import TableSpec
from .repo import DELIVERIES, ORIGINALS, Repo

NEW, MOVED, REDATED, DROPPED, REPLAYED, MERGED, PATCHED = (
    "new", "moved", "redated", "dropped", "replayed", "merged", "patched")


@dataclass(frozen=True)
class Foreign:
    """An entry from a commit outside the first-parent line (``csvh merge``).

    ``entry.source`` is ``delivery:<id>`` or ``commit:<sha>``; ``commit`` is
    the commit that made it, on the other branch.
    """

    entry: PlanEntry
    commit: str


@dataclass
class Step:
    """What happened to one plan entry (for the report)."""

    table: str
    date: str
    source: str
    action: str                     # NEW, MOVED, REDATED, DROPPED, REPLAYED, MERGED
    summary: Summary | None = None  # the entry's effect on the table, if it has one
    commit: str = ""                # the new commit ("" for DROPPED)
    was: str = ""                   # MOVED, REDATED: the delivery's source before
    sha256: str = ""                # NEW: the snapshot file's hash
    overrides: OverrideCount | None = None   # replayed deliveries: what they set back
    override_rows: list[Override] = field(default_factory=list)   # only with detail


@dataclass
class Rebuilt:
    start: str | None               # first old commit rewritten; None: nothing changed
    rewritten: int                  # old commits that got a new id
    tip: str                        # the new tip of the first-parent line
    steps: list[Step] = field(default_factory=list)
    base: str | None = None         # last commit kept unchanged (None: none kept)
    # (old, new, old was signed) per rewritten commit; old None: inserted, new None: dropped
    commits: list[tuple[str | None, str | None, bool]] = field(default_factory=list)
    old_tip: str = ""               # HEAD before the rebuild
    record: str = ""                # name of the rebuild record, once written


@dataclass
class _Item:
    """An entry of a table's new sequence."""

    entry: PlanEntry
    commit: str | None              # its existing commit, None for a new file
    is_delivery: bool
    keep: bool = False
    foreign: bool = False           # from another branch (csvh merge)


@dataclass
class _Table:
    spec: TableSpec
    roles: dict[str, _Item]                                   # kept old commit -> item
    redated: dict[str, _Item] = field(default_factory=dict)  # kept deliveries with a new date
    patched: set[str] = field(default_factory=set)  # kept deliveries that become patches
    rows: dict[str, tuple[str, str]] = field(default_factory=dict)  # delivery commit -> date, action
    gone: list[tuple[str, str, str]] = field(default_factory=list)  # (commit, name, date)


def _where(entry: PlanEntry, source: str) -> str:
    return f"{source} line {entry.line}" if entry.line else source


def _git_date(date: str) -> str:
    return f"{int(date_utc(date).timestamp())} +0000"


class _Engine:
    def __init__(self, repo: Repo, entries: list[PlanEntry], plan_dir: Path, source: str,
                 encoding: str, foreign: list[Foreign] = (), head: str | None = None,
                 detail: bool = False):
        self.repo, self.git = repo, repo.git
        self.detail = detail
        self.plan_dir, self.source, self.encoding = plan_dir, source, encoding
        head = head or gitx.rev_head(self.git)
        if head is None:
            raise DomainError("the repository has no commits")
        self.head = head
        self.chain: list[LogEntry] = gitx.git_log(self.git, head)
        self.pos = {e.commit: i for i, e in enumerate(self.chain)}
        self.tables: dict[str, _Table] = {}
        self.inserts: dict[int, list[tuple[datetime, int, str, _Item]]] = {}
        self.removed: set[int] = set()
        self.overlay: dict[str, str | None] = {}      # record files of all later trees
        self.names: dict[str, set[str]] = {}          # record names in use, per table
        self.steps: list[Step] = []
        self.cur: dict[str, str | None] = {}
        reg = repo.registry_at(head)         # a fresh clone has no working tree yet
        groups: dict[str, list[PlanEntry]] = {}
        for e in entries:
            groups.setdefault(e.table, []).append(e)
        others: dict[str, list[Foreign]] = {}
        for f in foreign:
            others.setdefault(f.entry.table, []).append(f)
            groups.setdefault(f.entry.table, [])
        for name, group in groups.items():
            try:
                spec = reg.select(name)
            except DomainError as err:
                where = _where(group[0], source) if group else source
                raise DomainError(f"{where}: {err}") from None
            self._plan_table(spec, group, others.get(name, []))
        self._check_groups()

    def _group_tables(self, commit: str) -> set[str]:
        """The tables whose delivery records a commit adds or changes."""
        return {p.split("/")[-2] for p in gitx.hist_changed_paths(self.git, commit)
                if p.startswith(f"{DELIVERIES}/") and p.endswith(".json")}

    def _check_groups(self) -> None:
        """A group commit that the plan changes is changed as a whole (5e)."""
        for c in {c for t in self.tables.values() for c in t.rows}:
            touched = [t for t in self.tables.values() if c in t.rows and (
                c not in t.roles or c in t.redated or c in t.patched)]
            if not touched:
                continue
            group = self._group_tables(c)
            if len(group) < 2:
                continue
            parts = {name: t for name, t in self.tables.items() if c in t.rows}
            missing = sorted(group - parts.keys())
            what = f"{self.source}: commit {c[:10]} is a group commit of {', '.join(sorted(group))}"
            if missing:
                raise DomainError(f"{what}; the plan changes it, so it must list its "
                                  f"deliveries of {', '.join(missing)} too")
            if len({t.rows[c] for t in parts.values()}) > 1:
                raise DomainError(f"{what}; its rows must have the same date and action")
            if len({c in t.roles for t in parts.values()}) > 1:
                for t in parts.values():           # one part moves: the others move with it
                    if c in t.roles:
                        self._unkeep(t, c)

    # ---- checking and placing ------------------------------------------------------

    def _plan_table(self, spec: TableSpec, group: list[PlanEntry],
                    foreign: list[Foreign] = ()) -> None:
        states = table_history(self.repo, spec.name, [self.head])
        old = plan_history(self.repo, spec, self.head, states=states)
        by_source = {e.source: (e, c) for e, c in old}
        commits = {c: (e, c) for e, c in old if e.commit is not None}
        used: dict[str, int] = {}
        rows: dict[str, tuple[str, str]] = {}
        now = datetime.now(timezone.utc)
        items: list[_Item] = []
        for e in group:
            where = _where(e, self.source)
            if date_utc(e.date) > now:
                raise DomainError(f"{where}: {e.date} lies in the future")
            hit = by_source.get(e.source)
            if hit is None and e.commit is not None:
                hits = [v for c, v in commits.items() if len(e.commit) >= 7
                        and c.startswith(e.commit)]
                if len(hits) > 1:
                    raise DomainError(f"{where}: {e.source} is ambiguous")
                hit = hits[0] if hits else None
            if hit is None and (e.delivery is not None or e.commit is not None):
                raise DomainError(f"{where}: {e.source} is not in the history of table "
                                  f"{spec.name}")
            if hit is not None:
                old_entry, commit = hit
                if commit in used:
                    raise DomainError(f"{where}: {old_entry.source} is listed twice (see line "
                                      f"{used[commit]})")
                used[commit] = e.line
                if old_entry.delivery is not None:
                    rows[commit] = (date_format(date_utc(e.date)), e.action)
                if e.action == DROP:               # handled below with the other removals
                    continue
                if old_entry.commit is not None and date_utc(e.date) != date_utc(old_entry.date):
                    raise DomainError(f"{where}: {old_entry.source} isn't a delivery and can't "
                                      f"be moved (its date is {old_entry.date})")
                e = dataclasses.replace(e, source=old_entry.source)
                if e.action in (PATCH_ACTION, SNAPSHOT_ACTION):
                    record = self._record(spec, commit, old_entry.delivery or "")
                    if e.action == SNAPSHOT_ACTION and not record.is_snapshot:
                        raise DomainError(f"{where}: {e.source} is a {record.command} "
                                          f"delivery, not a snapshot: its action can't be "
                                          f"snapshot")
                    if e.action == PATCH_ACTION and record.is_patch:
                        e = dataclasses.replace(e, action=KEEP)      # it is one already
                items.append(_Item(e, commit, old_entry.delivery is not None))
            else:
                if not (self.plan_dir / e.source).is_file():
                    raise DomainError(f"{where}: no such file: {e.source}")
                items.append(_Item(e, None, True))
        for e, c in old:
            if c not in used:
                hint = ("set its action to drop to remove it" if e.delivery is not None else
                        "commits that aren't deliveries can't be dropped")
                raise DomainError(f"{self.source}: {e.source} ({e.date}) is not in the plan; "
                                  f"{hint}")
        for f in foreign:                  # after this branch's own: they go first on a tie
            if date_utc(f.entry.date) > now:
                raise DomainError(f"{f.entry.source} ({f.commit[:10]}): {f.entry.date} lies "
                                  f"in the future")
            items.append(_Item(f.entry, f.commit, f.entry.delivery is not None, foreign=True))

        order = {id(it): k for k, it in enumerate(items)}
        seq = sorted(items, key=lambda it: (date_utc(it.entry.date), order[id(it)]))
        try:
            keep = plan_keep([self.pos[it.commit] if it.commit and not it.foreign else None
                              for it in seq],
                             [it.commit is not None and not it.is_delivery and not it.foreign
                              for it in seq])
        except ValueError:
            raise DomainError(f"{self.source}: the plan reorders commits of table {spec.name} "
                              f"that aren't deliveries") from None
        table = _Table(spec, {}, rows=rows)
        old_dates = {c: e.date for e, c in old}
        old_names = {c: e.delivery for e, c in old if e.delivery}
        # nothing goes before the table's first commit, usually its empty create
        first = self.pos[states[0].commit] if states else len(self.chain)
        created = date_format(date_utc(states[0].date)) if states else ""
        for j, (it, k) in enumerate(zip(seq, keep)):
            it.keep = k
            if k:
                table.roles[it.commit] = it            # type: ignore[index]
                if it.is_delivery and date_utc(it.entry.date) != date_utc(
                        old_dates[it.commit]):         # type: ignore[index]
                    table.redated[it.commit] = it      # type: ignore[index]
                if it.entry.action == PATCH_ACTION:
                    table.patched.add(it.commit)       # type: ignore[arg-type]
                continue
            nxt = next((self.pos[s.commit] for s, kk in zip(seq[j + 1:], keep[j + 1:])
                        if kk), len(self.chain))       # type: ignore[index]
            if nxt <= first:
                raise DomainError(f"{_where(it.entry, self.source)}: {it.entry.date} lies "
                                  f"before table {spec.name} was created ({created})")
            self.inserts.setdefault(nxt, []).append(
                (date_utc(it.entry.date), order[id(it)], spec.name, it))
        kept = {it.commit for it in seq if it.keep}
        for e, c in old:
            if e.delivery is not None and c not in kept:
                self._require_pure(spec, c, e.delivery)
                self.removed.add(self.pos[c])
                table.gone.append((c, e.delivery, e.date))
        for c in table.redated:
            table.gone.append((c, old_names[c], old_dates[c]))
        self.tables[spec.name] = table
        names = {Path(p).name[:-5] for p in gitx.tree_paths(self.git, self.head,
                                                            record_dir(spec.name))
                 if p.endswith(".json")}
        self.names[spec.name] = names - {n for _, n, _ in table.gone}

    def _unkeep(self, t: _Table, c: str) -> None:
        """Move a kept delivery out of its place: it is inserted before the table's next
        kept commit, like a moved one."""
        it = t.roles.pop(c)
        t.redated.pop(c, None)
        t.patched.discard(c)
        later = [self.pos[k] for k in t.roles if self.pos[k] > self.pos[c]]
        nxt = min(later, default=len(self.chain))
        self.inserts.setdefault(nxt, []).append((date_utc(it.entry.date), 0, t.spec.name, it))
        name = it.entry.delivery or ""
        self._require_pure(t.spec, c, name)
        self.removed.add(self.pos[c])
        old_date = next((e.date for e, cc in plan_history(self.repo, t.spec, self.head)
                         if cc == c), it.entry.date)
        t.gone = [g for g in t.gone if g[0] != c] + [(c, name, old_date)]
        self.names[t.spec.name].discard(name)

    def _require_pure(self, spec: TableSpec, commit: str, name: str) -> None:
        """A delivery that moves or is dropped must hold nothing but the delivery."""
        tables = self._group_tables(commit) | {spec.name}     # a group commit moves whole
        specs = [self.repo.spec_at(t, commit) for t in tables]
        paths = {s.path for s in specs if s is not None} | {spec.path}
        allowed = tuple(d for t in tables for d in (f"{record_dir(t)}/", f"{ORIGINALS}/{t}/"))
        others = [p for p in gitx.hist_changed_paths(self.git, commit)
                  if p not in paths and not p.startswith(allowed)]
        if others:
            raise DomainError(f"delivery {name} ({commit[:10]}) was committed together with "
                              f"other files ({', '.join(others[:3])}); it can't be moved or "
                              f"dropped")

    # ---- rewriting ------------------------------------------------------------------

    def run(self) -> Rebuilt:
        self._join_groups()
        changes = set(self.inserts) | self.removed | {
            self.pos[c] for t in self.tables.values() for c in (*t.redated, *t.patched)}
        for t in self.tables.values():
            for c, name, date in t.gone:
                if self.pos[c] in self.removed:
                    self.steps.append(Step(t.spec.name, date, f"delivery:{name}", DROPPED))
        if not changes:
            return Rebuilt(None, 0, self.head, [], self.head, old_tip=self.head)
        start = min(changes)
        parent = (self.chain[start].parents[0] if self.chain[start].parents else None) \
            if start < len(self.chain) else self.head
        for name, t in self.tables.items():
            self.cur[name] = self.repo.content_id(name, parent) if parent else None
            for c, rec, _ in t.gone:
                for p in gitx.tree_paths(self.git, c, record_dir(name)):
                    if Path(p).name.startswith(rec + "."):
                        self.overlay[p] = None
                for p in gitx.tree_paths(self.git, c, f"{ORIGINALS}/{name}"):
                    if Path(p).name == f"{rec}.csv":
                        self.overlay[p] = None
        # moved deliveries are reported once, when they are placed
        self.steps = [s for s in self.steps
                      if not any(it.entry.source == s.source for lst in self.inserts.values()
                                 for *_, it in lst)]
        rewritten = 0
        new_parent = parent
        commits: list[tuple[str | None, str | None, bool]] = []
        for i in range(start, len(self.chain) + 1):
            batches: dict[object, list[tuple[_Table, _Item]]] = {}
            for *_, name, it in sorted(self.inserts.get(i, []), key=lambda x: x[:2]):
                batches.setdefault(it.commit or id(it), []).append((self.tables[name], it))
            for batch in batches.values():
                new_parent = self._insert(batch, new_parent)
                commits.append((None, new_parent, False))
            if i == len(self.chain):
                break
            c = self.chain[i].commit
            if i in self.removed:
                commits.append((c, None, self._signed(c)))
                continue
            new = self._rewrite(c, new_parent)
            if new != c:
                rewritten += 1
                commits.append((c, new, self._signed(c)))
            new_parent = new
        return Rebuilt(self.chain[start].commit if start < len(self.chain) else None,
                       rewritten, new_parent or self.head, self.steps, parent, commits,
                       old_tip=self.head)

    def _join_groups(self) -> None:
        """Inserts from one old commit (a group commit) go in together, at the earliest place.

        Each part was placed before its own table's next commit; the group goes
        before the first of those. That must not put it before an earlier
        commit of one of its other tables.
        """
        where: dict[str, list[tuple[int, tuple]]] = {}
        for pos, lst in self.inserts.items():
            for x in lst:
                if x[3].commit is not None:
                    where.setdefault(x[3].commit, []).append((pos, x))
        for c, hits in where.items():
            if len(hits) < 2:
                continue
            target = min(pos for pos, _ in hits)
            for pos, x in hits:
                if pos == target:
                    continue
                t = self.tables[x[2]]
                if any(target <= self.pos[k] < pos for k in t.roles):
                    raise DomainError(
                        f"{self.source}: group commit {c[:10]} can't go to {x[3].entry.date}: "
                        f"table {x[2]} has a commit before that place in the history that "
                        f"comes after it there; move the group to another date")
                self.inserts[pos].remove(x)
                self.inserts.setdefault(target, []).append(x)
        for pos in [p for p, lst in self.inserts.items() if not lst]:
            del self.inserts[pos]

    def _signed(self, commit: str) -> bool:
        return "gpgsig" in gitx.obj_commit_read(self.git, commit).extra_headers

    def _rows(self, spec: TableSpec, blob: str | None) -> Iterator[Row]:
        return read_blob(self.repo, spec.schema, blob, blob[:10]) if blob else iter(())

    def _write(self, spec: TableSpec, rows: Iterable[Row]) -> str:
        return gitx.obj_blob_write(self.git, to_bytes(spec.schema.columns, rows))

    def _summary(self, spec: TableSpec, old: str | None, new: str | None) -> Summary:
        s = Summary()
        for ch in rows_diff(spec.schema, self._rows(spec, old), self._rows(spec, new)):
            s.add(ch)
        return s

    def _overrides(self, spec: TableSpec, old_parent: str | None, new_parent: str | None,
                   result: str | None) -> tuple[OverrideCount | None, list[Override]]:
        """What an entry replayed on new_parent instead of old_parent sets back."""
        if old_parent == new_parent:
            return None, []
        count, rows = OverrideCount(), []
        for o in rows_overrides(spec.schema, self._rows(spec, old_parent),
                                self._rows(spec, new_parent), self._rows(spec, result)):
            count.add(o)
            if self.detail:
                rows.append(o)
        return (count if count else None), rows

    def _refuse_derived(self, record: DeliveryRecord, action: str, ov: OverrideCount | None,
                        source: str) -> None:
        """A snapshot taken from another state sets back the rewrite: the plan must decide."""
        p = record.provenance
        if ov and record.is_snapshot and p.from_commit and action == KEEP:
            raise ReplayError(
                f"{source} is a snapshot taken from {p.from_commit[:10]} (snapshot --from), "
                f"and replayed here it sets back what the rewrite changed (overrides {ov}); "
                f"decide how to replay it: action patch or snapshot in the plan "
                f"(csvh merge: --replay ID=patch|snapshot)")

    def _parent_content(self, table: str, commit: str) -> str | None:
        """The table's content in the first parent of commit."""
        parents = gitx.obj_commit_read(self.git, commit).parents
        return self.repo.content_id(table, parents[0]) if parents else None

    def _name(self, table: str, record: DeliveryRecord) -> str:
        base = name = record.name
        n = 2
        while name in self.names[table]:
            name, n = f"{base}-{n}", n + 1
        self.names[table].add(name)
        return name

    def _record_files(self, spec: TableSpec, name: str, record: DeliveryRecord,
                      keys: tuple | None, original: str | None) -> None:
        """Put a delivery's record (and keys file, original) into all later trees."""
        d = record_dir(spec.name)
        self.overlay[f"{d}/{name}.json"] = gitx.obj_blob_write(self.git, record_bytes(record))
        self.overlay[f"{d}/{name}.keys.csv"] = \
            gitx.obj_blob_write(self.git, to_bytes(*keys)) if keys is not None else None
        if original is not None:
            self.overlay[f"{ORIGINALS}/{spec.name}/{name}.csv"] = original

    def _record(self, spec: TableSpec, commit: str, name: str) -> DeliveryRecord:
        ref = DeliveryRef(spec.name, name, f"{record_dir(spec.name)}/{name}.json", commit)
        return load_record(self.repo, ref)[0]

    def _replay_delivery(self, spec: TableSpec, commit: str, name: str, as_of: str | None,
                         as_patch: bool = False) -> tuple[str, DeliveryRecord, tuple | None]:
        """Replay an existing delivery on the current state: (blob, record, keys file).

        A patch (or a delivery replayed ``as_patch``) is merged per cell: base =
        its old parent, ours = the current state, theirs = its commit.
        """
        ref = DeliveryRef(spec.name, name, f"{record_dir(spec.name)}/{name}.json", commit)
        record, keys = load_record(self.repo, ref)
        if as_patch:
            record = delivery_as_patch(record)
        if record.is_patch:
            if as_of is not None:
                record = dataclasses.replace(
                    record, provenance=dataclasses.replace(record.provenance, as_of=as_of))
            blob = self._write(spec, replay_edit(
                spec.schema, self._rows(spec, self._parent_content(spec.name, commit)),
                self._rows(spec, self.cur[spec.name]),
                self._rows(spec, self.repo.content_id(spec.name, commit))))
            return blob, record, None
        header, delivered = delivery_rebuild(
            spec.schema, record, self._rows(spec, self.repo.content_id(spec.name, commit)), keys)
        if as_of is not None:
            record = dataclasses.replace(
                record, provenance=dataclasses.replace(record.provenance, as_of=as_of))
        replay = DeliveryReplay(spec.schema, record, header, delivered,
                                self._rows(spec, self.cur[spec.name]))
        blob = self._write(spec, replay.rows)
        new_record, new_keys = replay.record()
        return blob, new_record, new_keys

    def _insert(self, batch: list[tuple[_Table, _Item]], parent: str | None) -> str:
        """One new commit for entries that belong together (one old commit, or one new file)."""
        changes: dict[str, str] = {}
        steps: list[Step] = []
        head = None
        for t, it in batch:
            path, blob, step, meta = self._insert_one(t, it, parent)
            changes[path] = blob
            steps.append(step)
            head = head or meta
        message, author, committer, date = head          # type: ignore[misc]
        tree = gitx.obj_tree_edit(self.git, parent, {**self.overlay, **changes})
        new = gitx.obj_commit_write(self.git, tree, (parent,) if parent else (), message,
                                    Ident(author.name, author.email, date),
                                    Ident(committer.name, committer.email, date))
        for st in steps:
            st.commit = new
        self.steps += steps
        return new

    def _insert_one(self, t: _Table, it: _Item, parent: str | None):
        """The table content of one inserted entry: (path, blob, step, commit metadata)."""
        spec, e = t.spec, it.entry
        path = (self.repo.spec_at(spec.name, parent) or spec).path if parent else spec.path
        before = self.cur[spec.name]
        ov, ov_rows = None, []
        try:
            was = sha = ""
            if it.commit is None:                      # a new snapshot file
                data = (self.plan_dir / e.source).read_bytes()
                sha = hashlib.sha256(data).hexdigest()
                rows, _ = read_snapshot(spec, data, e.source, e.encoding or self.encoding)
                blob = self._write(spec, rows)
                record = delivery_snapshot_record(Provenance(
                    sha, e.source, Provenance.now(), e.label,
                    e.encoding or self.encoding, e.date))
                name = self._name(spec.name, record)
                original = gitx.obj_blob_write(self.git, data) if spec.keep_originals else None
                self._record_files(spec, name, record, None, original)
                summary = self._summary(spec, before, blob)
                message = f"snapshot {Path(e.source).name}: {summary}\n".encode()
                author = gitx.obj_ident(self.git, "AUTHOR")
                committer = gitx.obj_ident(self.git, "COMMITTER")
                action = NEW
            elif it.foreign and not it.is_delivery:   # another branch's hand edit or merge
                blob = self._replay_foreign_edit(spec, it.commit, before)
                name = ""
                summary = self._summary(spec, before, blob)
                info = gitx.obj_commit_read(self.git, it.commit)
                message, author, committer = info.message, info.author, info.committer
                action = MERGED
            elif it.foreign:                           # another branch's delivery
                name = e.delivery or ""
                if name in self.names[spec.name]:
                    raise DomainError(f"a delivery named {name} exists already")
                self.names[spec.name].add(name)
                if e.action == SNAPSHOT_ACTION and not self._record(spec, it.commit,
                                                                     name).is_snapshot:
                    raise ReplayError(f"{e.source} is not a snapshot delivery: it can't be "
                                      f"replayed as a snapshot")
                blob, record, keys = self._replay_delivery(spec, it.commit, name, None,
                                                           e.action == PATCH_ACTION)
                if not record.is_patch:
                    ov, ov_rows = self._overrides(
                        spec, self._parent_content(spec.name, it.commit), before, blob)
                    self._refuse_derived(record, e.action, ov, e.source)
                original = self.repo.objects.object_id(
                    f"{it.commit}:{ORIGINALS}/{spec.name}/{name}.csv")
                self._record_files(spec, name, record, keys, original)
                summary = self._summary(spec, before, blob)
                info = gitx.obj_commit_read(self.git, it.commit)
                message, author, committer = info.message, info.author, info.committer
                action = MERGED
            else:                                      # a moved delivery
                old_name = e.delivery or ""
                was = f"delivery:{old_name}"
                blob, record, keys = self._replay_delivery(spec, it.commit, old_name, e.date,
                                                           e.action == PATCH_ACTION)
                if not record.is_patch:
                    ov, ov_rows = self._overrides(
                        spec, self._parent_content(spec.name, it.commit), before, blob)
                    self._refuse_derived(record, e.action, ov, e.source)
                name = self._name(spec.name, record)
                original = self.repo.objects.object_id(
                    f"{it.commit}:{ORIGINALS}/{spec.name}/{old_name}.csv")
                self._record_files(spec, name, record, keys, original)
                summary = self._summary(spec, before, blob)
                info = gitx.obj_commit_read(self.git, it.commit)
                message, author, committer = info.message, info.author, info.committer
                action = PATCHED if e.action == PATCH_ACTION else MOVED
        except (CsvhError, OSError) as err:
            if it.foreign:
                subject = (gitx.obj_commit_read(self.git, it.commit).message
                           .decode(errors="replace").splitlines() or [""])[0]
                raise DomainError(f"cannot merge: {e.source} at {it.commit[:10]} ({subject}): "
                                  f"{err}") from None
            raise DomainError(f"cannot rebuild: {_where(e, self.source)}: {err}") from None
        self.cur[spec.name] = blob
        src = e.source if action == NEW or not name else f"delivery:{name}"
        step = Step(spec.name, e.date, src, action, summary, "", was, sha, ov, ov_rows)
        return path, blob, step, (message, author, committer, _git_date(e.date))

    def _replay_foreign_edit(self, spec: TableSpec, commit: str, before: str | None) -> str:
        """Another branch's change that isn't a delivery, merged per cell onto ``before``."""
        info = gitx.obj_commit_read(self.git, commit)
        old_parent = info.parents[0] if info.parents else None
        blob_c = self.repo.content_id(spec.name, commit)
        if blob_c is None:
            raise ReplayError("the commit removes the table; that can't be merged yet")
        blob_p = self.repo.content_id(spec.name, old_parent) if old_parent else None
        return self._write(spec, replay_edit(spec.schema, self._rows(spec, blob_p),
                                             self._rows(spec, before), self._rows(spec, blob_c)))

    def _rewrite(self, c: str, parent: str | None) -> str:
        info = gitx.obj_commit_read(self.git, c)
        old_parent = info.parents[0] if info.parents else None
        changes: dict[str, str | None] = {}
        author, committer = info.author, info.committer
        for name, t in self.tables.items():
            spec = t.spec
            cspec = self.repo.spec_at(name, c)
            blob_c = self.repo.content_id(name, c)
            blob_p = self.repo.content_id(name, old_parent) if old_parent else None
            before = self.cur[name]
            it = t.roles.get(c)
            redate = t.redated.get(c)
            name_now = ""
            ov, ov_rows = None, []
            try:
                if it is None:
                    content = before                   # not a commit of this table
                elif before == blob_p and redate is None and c not in t.patched:
                    content = blob_c                   # same base: unchanged
                elif it.is_delivery:
                    old_name = it.entry.delivery or ""
                    content, record, keys = self._replay_delivery(
                        spec, c, old_name, redate.entry.date if redate else None,
                        c in t.patched)
                    if not record.is_patch:
                        ov, ov_rows = self._overrides(spec, blob_p, before, content)
                        self._refuse_derived(record, it.entry.action, ov, it.entry.source)
                    name_now = self._name(name, record) if redate else old_name
                    original = self.repo.objects.object_id(
                        f"{c}:{ORIGINALS}/{name}/{old_name}.csv")
                    self._record_files(spec, name_now, record, keys, original)
                    if redate:
                        date = _git_date(redate.entry.date)
                        author = Ident(author.name, author.email, date)
                        committer = Ident(committer.name, committer.email, date)
                elif blob_c is None:
                    content = None                     # the table was removed here
                elif blob_p is None:
                    if before is not None:
                        raise ReplayError("the table already exists before it is added")
                    content = blob_c
                else:
                    content = self._write(spec, replay_edit(
                        spec.schema, self._rows(spec, blob_p), self._rows(spec, before),
                        self._rows(spec, blob_c)))
            except CsvhError as err:
                what = it.entry.source if it else "commit"
                subject = (info.message.decode(errors="replace").splitlines() or [""])[0]
                raise DomainError(f"cannot rebuild: {what} at {c[:10]} ({subject}): "
                                  f"{err}") from None
            if cspec is not None:
                changes[cspec.path] = content
            self.cur[name] = content
            if it is not None and (content != blob_c or redate or ov or c in t.patched):
                action = PATCHED if c in t.patched else REDATED if redate else REPLAYED
                src = it.entry.source if not redate else f"delivery:{name_now}"
                self.steps.append(Step(name, it.entry.date, src, action,
                                       self._summary(spec, before, content),
                                       was=it.entry.source if redate else "",
                                       overrides=ov, override_rows=ov_rows))
        tree = gitx.obj_tree_edit(self.git, c, {**self.overlay, **changes})
        parents = ((parent,) if parent else ()) + info.parents[1:]
        new = gitx.obj_commit_write(self.git, tree, parents, info.message, author, committer)
        for s in self.steps:
            if s.commit == "" and s.action in (REDATED, REPLAYED, PATCHED):
                s.commit = new
        return new


def rebuild_history(repo: Repo, entries: list[PlanEntry], plan_dir: Path, source: str,
                    encoding: str = UTF8, foreign: list[Foreign] = (), head: str | None = None,
                    detail: bool = False) -> Rebuilt:
    """Write the history a plan describes into the repository's objects; move no ref.

    ``plan_dir`` is where file sources are relative to; ``encoding`` is their
    default encoding. Raises DomainError for an invalid plan or a commit that
    can't be replayed; nothing then points to the objects written so far.
    ``foreign``: entries of another branch to merge in (section 5d). ``head``:
    the commit to build on, if not HEAD. ``detail``: keep every override of the
    steps (``Step.override_rows``), not only their counts.
    """
    return _Engine(repo, entries, plan_dir, source, encoding, foreign, head, detail).run()
