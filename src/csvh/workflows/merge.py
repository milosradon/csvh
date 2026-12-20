"""``csvh merge``: merge a branch with deliveries (docs/plan.md, section 5d).

The other branch's entries are replayed by date on this branch's first-parent
line, in place when they all lie at the tip, else in a new clone; then a merge
commit joins the other branch, for everything that isn't csvh's.
"""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass, field
from pathlib import Path

from .. import gitx
from ..algebra import PATCH_ACTION, PLAN_COLUMNS, SNAPSHOT_ACTION, PlanEntry
from ..csvio import to_bytes
from ..domain import (DELIVERIES, ORIGINALS, DomainError, Foreign, MergeSide, Rebuilt, Repo,
                      export_plan, merge_side, rebuild_history, replay_create)
from .rebuild import rebuild_into_clone

UP_TO_DATE, FAST_FORWARD, MERGED, CONFLICTS, DRY = (
    "up to date", "fast-forward", "merged", "conflicts", "dry")


@dataclass
class Merged:
    rev: str
    old_head: str
    status: str                     # UP_TO_DATE, FAST_FORWARD, MERGED, CONFLICTS, DRY
    side: MergeSide | None = None
    rebuilt: Rebuilt | None = None
    clone: bool = False             # built in a new clone
    commit: str = ""                # the merge commit, once made
    unmerged: list[str] = field(default_factory=list)   # other files left to resolve


def merge(repo: Repo, rev: str, *, clone: Path | None = None, dry: bool = False,
          message: str | None = None, install_command: list[str] | None = None,
          detail: bool = False, replay: dict[str, str] | None = None) -> Merged:
    """Merge ``rev`` into the current branch (section 5d).

    ``replay``: delivery id (or unique prefix) of ``rev`` -> ``patch`` or
    ``snapshot``, how to replay it (section 5e; like a plan's action).
    """
    git = repo.git
    branch = gitx.rev_branch(git)
    if branch is None:
        raise DomainError("HEAD is detached; check out the branch to merge into")
    head = gitx.rev_head(git)
    if head is None:
        raise DomainError("the repository has no commits")
    if gitx.repo_busy(git):
        raise DomainError("a merge, cherry-pick, revert or rebase is in progress; finish or "
                          "abort it first")
    if gitx.run_text(git, "status", "--porcelain", "--untracked-files=no").strip():
        raise DomainError("there are uncommitted changes; commit or stash them first")
    other = gitx.rev_resolve(git, rev)
    if gitx.rev_is_ancestor(git, other, head):
        return Merged(rev, head, UP_TO_DATE)
    if gitx.rev_is_ancestor(git, head, other):
        if not dry:
            gitx.run(git, "merge", "--ff-only", "--quiet", other)
        return Merged(rev, head, DRY if dry else FAST_FORWARD)

    side = merge_side(repo, head, other, rev)
    side.foreign = _replay_actions(side.foreign, replay or {}, rev)
    reg = repo.registry_at(head)
    entries: list[PlanEntry] = []
    for name in sorted({f.entry.table for f in side.foreign}):
        if name in reg.tables:
            entries += export_plan(repo, reg.tables[name], head)
    source = f"csvh merge {rev}"
    msg = message or _default_message(repo, rev)

    if side.past:
        f, last = side.past[0]
        if clone is None and not dry:
            raise DomainError(
                f"{f.entry.source} of {rev} ({f.entry.date}) lies before the last commit of "
                f"table {f.entry.table} here ({last.isoformat()}); merging it rewrites the "
                f"history, so pass --clone DIR to build the result in a new clone")
        result = Merged(rev, head, DRY if dry else MERGED, side, clone=True)

        def prepare(work: Repo) -> str:
            base = head
            for t in side.new_tables:
                base = replay_create(work, t, base)
            return base

        def finish(work: Repo) -> None:
            result.commit, result.unmerged = _merge_commit(work, other, msg)
            if result.unmerged:
                result.status = CONFLICTS

        plan = to_bytes(PLAN_COLUMNS, (e.row() for e in entries + [f.entry for f in
                                                                    side.foreign]))
        result.rebuilt = rebuild_into_clone(
            repo, entries, repo.root, source, clone, plan_bytes=plan, command="merge", dry=dry,
            install_command=install_command, foreign=side.foreign, prepare=prepare,
            finish=finish, detail=detail)
        return result

    base = head
    for t in side.new_tables:
        base = replay_create(repo, t, base)
    rebuilt = rebuild_history(repo, entries, repo.root, source, foreign=side.foreign, head=base,
                              detail=detail)
    if rebuilt.start is not None:                       # placed at the tip by construction
        raise DomainError("internal error: an in-place merge would rewrite the history")
    result = Merged(rev, head, DRY if dry else MERGED, side, rebuilt)
    if dry:
        return result
    gitx.run(git, "merge", "--ff-only", "--quiet", rebuilt.tip)
    result.commit, result.unmerged = _merge_commit(repo, other, msg)
    if result.unmerged:
        result.status = CONFLICTS
    return result


def _default_message(repo: Repo, rev: str) -> str:
    for ref, what in ((f"refs/heads/{rev}", "branch"),
                      (f"refs/remotes/{rev}", "remote-tracking branch")):
        if gitx.run(repo.git, "rev-parse", "--verify", "--quiet", ref, check=False
                    ).returncode == 0:
            return f"Merge {what} '{rev}'"
    return f"Merge commit '{rev}'"


def _merge_commit(repo: Repo, other: str, message: str) -> tuple[str, list[str]]:
    """The merge commit on top of the replayed commits (section 5d, step 5).

    git merges everything that isn't csvh's; the tables and their record
    folders keep the replayed state, which holds both sides. Returns the merge
    commit, or "" and the paths left unmerged for the user. If the replay made
    ``other`` itself (the same entries on the same parent give the same
    commits), it is contained already, and no merge commit is needed: "".
    """
    git = repo.git
    tip = gitx.rev_head(git) or ""
    if gitx.rev_is_ancestor(git, other, tip):
        return "", []
    p = gitx.run(git, "-c", "merge.csvh.driver=true", "merge", "--no-ff", "--no-commit",
                 "-m", message, other, check=False)
    if not gitx.repo_busy(git):
        err = (p.stderr or p.stdout).decode(errors="replace").strip()
        raise DomainError(f"git merge failed: {err}; the replayed commits are on the branch "
                          f"already")
    reg = repo.registry_at(tip)
    paths = [s.path for s in reg.tables.values()] + [DELIVERIES, ORIGINALS]
    present = [x for x in paths if repo.objects.object_id(f"{tip}:{x}") is not None
               or gitx.run_text(git, "ls-files", "--", x).strip()]
    if present:
        gitx.run(git, "restore", f"--source={tip}", "--staged", "--worktree", "--", *present)
    for spec in reg.tables.values():
        repo.conflict_file(spec.name).unlink(missing_ok=True)
    unmerged = sorted(set(gitx.run_text(git, "diff", "--name-only", "--diff-filter=U")
                          .split()))
    if unmerged:
        return "", unmerged
    gitx.run(git, "commit", "--quiet", "--no-edit")
    return gitx.rev_head(git) or "", []


def _replay_actions(foreign: list[Foreign], replay: dict[str, str], rev: str) -> list[Foreign]:
    """The other branch's entries with the actions ``--replay`` gives them."""
    actions: dict[str, str] = {}
    names = [f.entry.delivery for f in foreign if f.entry.delivery]
    for ident, action in replay.items():
        if action not in (PATCH_ACTION, SNAPSHOT_ACTION):
            raise DomainError(f"--replay {ident}={action}: the action must be patch or snapshot")
        hits = [n for n in names if n == ident] or [n for n in names if n.startswith(ident)]
        if not hits:
            raise DomainError(f"--replay {ident}: no delivery of {rev} to merge has that id")
        if len(hits) > 1:
            raise DomainError(f"--replay {ident} is ambiguous: {', '.join(hits[:5])}")
        actions[hits[0]] = action
    return [dataclasses.replace(f, entry=dataclasses.replace(f.entry, action=actions[
        f.entry.delivery])) if f.entry.delivery in actions else f for f in foreign]
