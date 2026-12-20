"""Validation of committed and staged tables (``csvh check``, hooks)."""

from __future__ import annotations

from dataclasses import dataclass

from .. import CsvhError, gitx
from ..algebra import Schema
from ..store import canonical_bytes
from .deliveries import DeliveryRef, load_record, verify
from .errors import EditionError
from .history import record_dir
from .merge import merge_missing
from .rebuilds import REBUILDS, check_record, rebuild_records
from .repo import DELIVERIES, Repo


@dataclass(frozen=True)
class Problem:
    where: str           # commit (short) or "staged"
    table: str
    message: str
    constant: bool = False
    warning: bool = False     # reported, but not a failure (hand edits)

    def __str__(self) -> str:
        return f"{self.where} {self.table}: {'warning: ' if self.warning else ''}{self.message}"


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
    problems += check_merges(repo, revs)
    problems += check_hand_edits(repo, revs)
    return problems


HAND_EDIT_HINT = ("deliver edits with 'csvh commit' (see docs/plan.md, 5e); a rebuild or "
                  "merge replays this commit per cell")


def check_hand_edits(repo: Repo, revs: list[str]) -> list[Problem]:
    """Warnings for commits that changed a table's rows without a delivery record.

    Merge commits are left to the merge guard; a table's first commit (its
    ``create``) and commits that keep its content (``mv``) aren't edits.
    """
    problems: list[Problem] = []
    added = gitx.hist_added_paths(repo.git, revs, DELIVERIES, first_parent=False)
    for e in gitx.git_log(repo.git, *(revs or ["HEAD"]), first_parent=False):
        if len(e.parents) != 1:
            continue
        try:
            reg, preg = repo.registry_at(e.commit), repo.registry_at(e.parents[0])
        except CsvhError:
            continue
        records = added.get(e.commit, [])
        for name in reg.tables.keys() & preg.tables.keys():
            if repo.content_id(name, e.commit) == repo.content_id(name, e.parents[0]):
                continue
            if any(p.startswith(record_dir(name) + "/") and p.endswith(".json")
                   for p in records):
                continue
            problems.append(Problem(e.commit[:10], name, f"hand edit: rows changed without a "
                                    f"delivery record; {HAND_EDIT_HINT}", warning=True))
    return problems


MERGE_HINT = "merge branches with deliveries with 'csvh merge' (see docs/plan.md, 5d)"
REBASE_HINT = ("the branch's deliveries are all edits (patches): rebase the branch onto this "
               "one ('git rebase'), then merge it fast-forward (see docs/plan.md, 5d)")


def only_patches(repo: Repo, missing: list[tuple[str, str, str]]) -> bool:
    """Whether every delivery a merge would leave off the first-parent line is a patch."""
    for table, name, commit in missing:
        try:
            record, _ = load_record(repo, DeliveryRef(table, name,
                                                      f"{record_dir(table)}/{name}.json", commit))
        except CsvhError:
            return False
        if not record.is_patch:
            return False
    return True


def merge_hint(repo: Repo, missing: list[tuple[str, str, str]]) -> str:
    return REBASE_HINT if only_patches(repo, missing) else MERGE_HINT


def check_merges(repo: Repo, revs: list[str]) -> list[Problem]:
    """Merge commits in revs that leave deliveries off the first-parent line (section 5d)."""
    problems = []
    for e in gitx.git_log(repo.git, *(revs or ["HEAD"]), first_parent=False):
        for other in e.parents[1:]:
            missing = merge_missing(repo, e.parents[0], other)
            hint = merge_hint(repo, missing) if missing else ""
            for table, name, commit in missing:
                problems.append(Problem(e.commit[:10], table,
                                        f"merge brings delivery {name} ({commit[:10]}), which "
                                        f"is not on the first-parent line; {hint}"))
    return problems


def merge_in_progress_problems(repo: Repo) -> list[Problem]:
    """The guard of the pre-commit and pre-merge-commit hooks: a plain git merge that
    would leave the merged branch's deliveries off the first-parent line."""
    try:
        other = gitx.rev_resolve(repo.git, "MERGE_HEAD")
    except gitx.GitError:
        return []
    head = gitx.rev_head(repo.git)
    if head is None:
        return []
    missing = merge_missing(repo, head, other)
    if not missing:
        return []
    tables = sorted({t for t, _, _ in missing})
    then = ("rebase the branch onto this one ('git rebase'; its deliveries are all edits), "
            "then merge it fast-forward" if only_patches(repo, missing)
            else "'csvh merge <branch>'")
    return [Problem("staged", t, f"the merged branch has {sum(1 for m in missing if m[0] == t)} "
                    f"deliveries that are not on this branch (e.g. "
                    f"{next(n for tt, n, _ in missing if tt == t)}); a plain git merge would "
                    f"leave them off the first-parent line. Run 'git merge --abort', then "
                    f"{then}")
            for t in tables]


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
        problems += _group_problems(repo, commit, [p for p in paths if p.endswith(".json")])
        for path in paths:
            if not path.endswith(".json"):
                continue
            table, name = path.split("/")[-2], path.split("/")[-1][:-5]
            ps = parents.get(commit, ())
            msg = verify(repo, DeliveryRef(table, name, path, commit), ps[0] if ps else None)
            if msg:
                problems.append(Problem(commit[:10], table, f"delivery {name}: {msg}"))
    return problems


def _group_problems(repo: Repo, commit: str, records: list[str]) -> list[Problem]:
    """A commit with deliveries of several tables: only patches may share a commit (5e)."""
    tables = {p.split("/")[-2] for p in records}
    if len(tables) < 2:
        return []
    others = []
    for path in records:
        table, name = path.split("/")[-2], path.split("/")[-1][:-5]
        try:
            record, _ = load_record(repo, DeliveryRef(table, name, path, commit))
        except CsvhError as e:
            return [Problem(commit[:10], table, f"delivery {name}: {e}")]
        if not record.is_patch:
            others.append(f"{name} ({record.command})")
    if not others:
        return []
    return [Problem(commit[:10], ", ".join(sorted(tables)),
                    f"the commit holds deliveries of several tables, but only patches may "
                    f"share a commit (csvh group-commit): {', '.join(others)}")]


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
    problems += merge_in_progress_problems(repo)
    problems += staged_hand_edits(repo, reg, head)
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


def staged_hand_edits(repo: Repo, reg, head: str | None) -> list[Problem]:
    """Tables whose staged rows differ from HEAD without a new delivery record (pre-commit).

    Edits go through ``csvh commit``; csvh's own commits stage a record. A
    merge being concluded is left to the merge guard.
    """
    if head is None or gitx.repo_path(repo.git, "MERGE_HEAD").exists():
        return []
    old = repo.registry_at(head)
    added = set(gitx.run_text(repo.git, "diff", "--cached", "--name-only", "--diff-filter=A",
                              "--no-renames", "HEAD", "--", DELIVERIES).split("\n"))
    problems = []
    for spec in reg.tables.values():
        if spec.name not in old.tables:
            continue                                   # created by this commit
        staged = gitx.index_blob_id(repo.git, spec.path)
        before = repo.content_id(spec.name, head)
        if staged is None or before is None or staged == before:
            continue
        if any(p.startswith(record_dir(spec.name) + "/") and p.endswith(".json") for p in added):
            continue
        problems.append(Problem("staged", spec.name,
                                f"a plain commit of changed rows is a hand edit: deliver it "
                                f"with 'csvh commit -t {spec.name}' (see docs/plan.md, 5e); "
                                f"'git commit --no-verify' makes it anyway"))
    return problems
