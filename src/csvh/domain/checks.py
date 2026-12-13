"""Validation of committed and staged tables (``csvh check``, hooks)."""

from __future__ import annotations

from dataclasses import dataclass

from .. import CsvhError
from ..algebra import Schema
from ..store import canonical_bytes
from .repo import Repo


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
    for e in repo.git.log(*(revs or ["HEAD"]), first_parent=False):
        where = e.commit[:10]
        try:
            reg = repo.registry_at(e.commit)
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
            blob = repo.git.object_id(f"{e.commit}:{spec.path}")
            if blob is None:
                problems.append(Problem(where, spec.name, f"table file {spec.path} is missing"))
                continue
            if (spec.name, blob) in checked:
                continue
            checked.add((spec.name, blob))
            msg = blob_problem(spec.schema, repo.git.blob(blob) or b"", f"{where}:{spec.path}")
            if msg:
                problems.append(Problem(where, spec.name, msg))
    return problems


def check_staged(repo: Repo) -> list[Problem]:
    """Check the staged version of every table (pre-commit)."""
    problems: list[Problem] = []
    reg = repo.registry()
    head = repo.git.head()
    if head:
        old = repo.registry_at(head)
        for name in reg.tables.keys() & old.tables.keys():
            for msg in old.tables[name].constant_changes(reg.tables[name]):
                problems.append(Problem("staged", name, msg, constant=True))
    for spec in reg.tables.values():
        if repo.conflict_file(spec.name).exists():
            problems.append(Problem("staged", spec.name,
                                    "unresolved merge conflicts; run 'csvh resolve'"))
        blob = repo.git.staged_blob_id(spec.path)
        if blob is None:
            continue
        msg = blob_problem(spec.schema, repo.git.blob(blob) or b"", f"staged {spec.path}")
        if msg:
            problems.append(Problem("staged", spec.name, msg))
    return problems
