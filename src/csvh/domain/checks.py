"""Validation of committed and staged tables (``csvh check``, hooks)."""

from __future__ import annotations

from dataclasses import dataclass

from .. import CsvhError, gitx
from ..algebra import Schema
from ..store import canonical_bytes
from .deliveries import DeliveryRef, verify
from .errors import EditionError
from .rebuilds import REBUILDS, check_record, rebuild_records
from .repo import DELIVERIES, Repo


@dataclass(frozen=True)
class Problem:
    where: str           # commit (short) or "staged"
    table: str
    message: str
    constant: bool = False

    def __str__(self) -> str:
        return f"{self.where} {self.table}: {self.message}"


def blob_problem(schema: Schema, data: bytes, source: str) -> str | None:
    """Why a blob is not a valid canonical table, or None if it is."""
    try:
        canon = canonical_bytes(schema, data, source)
    except CsvhError as e:
        return str(e)
    if canon != data:
        return "not in canonical form (committed without 'csvh install'?)"
    return None


def check_commits(repo: Repo, revs: list[str]) -> list[Problem]:
    """Check every commit in revs (all parents, not only first-parent)."""
    problems: list[Problem] = []
    checked: set[tuple[str, str]] = set()     # (table, blob) already validated
    for e in gitx.git_log(repo.git, *(revs or ["HEAD"]), first_parent=False):
        where = e.commit[:10]
        try:
            reg = repo.registry_at(e.commit)
        except EditionError:
            raise                     # this csvh can't judge the commit: stop, exit code 5
        except CsvhError as err:
            problems.append(Problem(where, ".csvh/tables.json", str(err)))
            continue
        for parent in e.parents:
            try:
                preg = repo.registry_at(parent)
            except CsvhError:
                continue
            for name in reg.tables.keys() & preg.tables.keys():
                for msg in preg.tables[name].constant_changes(reg.tables[name]):
                    problems.append(Problem(where, name, msg, constant=True))
        for spec in reg.tables.values():
            blob = repo.objects.object_id(f"{e.commit}:{spec.path}")
            if blob is None:
                problems.append(Problem(where, spec.name, f"table file {spec.path} is missing"))
                continue
            if (spec.name, blob) in checked:
                continue
            checked.add((spec.name, blob))
            msg = blob_problem(spec.schema, repo.objects.blob(blob) or b"", f"{where}:{spec.path}")
            if msg:
                problems.append(Problem(where, spec.name, msg))
    if not problems:                  # replaying needs valid tables
        problems += check_deliveries(repo, revs)
    problems += check_rebuilds(repo, revs)
    return problems


def check_rebuilds(repo: Repo, revs: list[str]) -> list[Problem]:
    """Check every rebuild record added in revs (section 5c, step 8)."""
    revs = revs or ["HEAD"]
    tip = gitx.run_text(repo.git, "rev-list", "-1", *revs, "--").strip()
    if not tip:
        return []
    in_range = {e.commit for e in gitx.git_log(repo.git, *revs, first_parent=False)}
    records = rebuild_records(repo, tip)
    problems = []
    changed = gitx.hist_added_paths(repo.git, revs, REBUILDS, first_parent=False,
                                    diff_filter="MD")
    for commit, paths in changed.items():
        for path in paths:
            problems.append(Problem(commit[:10], ".csvh/rebuilds",
                                    f"{path} was changed or removed; rebuild records are "
                                    f"never changed"))
    for i, rec in enumerate(records):
        if rec.commit in in_range:
            for msg in check_record(repo, rec, records[i + 1:]):
                problems.append(Problem(rec.commit[:10], ".csvh/rebuilds",
                                        f"rebuild record {rec.name}: {msg}"))
    return problems


def check_deliveries(repo: Repo, revs: list[str]) -> list[Problem]:
    """Replay every delivery added in revs and compare with its commit."""
    problems: list[Problem] = []
    parents = {e.commit: e.parents for e in gitx.git_log(repo.git, *(revs or ["HEAD"]),
                                                     first_parent=False)}
    added = gitx.hist_added_paths(repo.git, revs, DELIVERIES, first_parent=False)
    for commit, paths in added.items():
        for path in paths:
            if not path.endswith(".json"):
                continue
            table, name = path.split("/")[-2], path.split("/")[-1][:-5]
            ps = parents.get(commit, ())
            msg = verify(repo, DeliveryRef(table, name, path, commit), ps[0] if ps else None)
            if msg:
                problems.append(Problem(commit[:10], table, f"delivery {name}: {msg}"))
    return problems


def check_staged(repo: Repo) -> list[Problem]:
    """Check the staged version of every table (pre-commit)."""
    problems: list[Problem] = []
    reg = repo.registry(write=True)
    head = gitx.rev_head(repo.git)
    if head:
        old = repo.registry_at(head)
        for name in reg.tables.keys() & old.tables.keys():
            for msg in old.tables[name].constant_changes(reg.tables[name]):
                problems.append(Problem("staged", name, msg, constant=True))
    for spec in reg.tables.values():
        if repo.has_conflicts(spec):
            problems.append(Problem("staged", spec.name,
                                    "unresolved merge conflicts; run 'csvh resolve'"))
        blob = gitx.index_blob_id(repo.git, spec.path)
        if blob is None:
            continue
        msg = blob_problem(spec.schema, repo.objects.blob(blob) or b"", f"staged {spec.path}")
        if msg:
            problems.append(Problem("staged", spec.name, msg))
    return problems
