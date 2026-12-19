"""history rebuild: build the history a plan describes, in a new clone (docs/plan.md, 5c)."""

from __future__ import annotations

import dataclasses
import shutil
import tempfile
from collections.abc import Callable, Sequence
from pathlib import Path

from .. import gitx
from ..csvio import UTF8
from ..domain import (DomainError, Foreign, Rebuilt, Repo, read_plan, rebuild_history,
                      record_rebuild)
from ..algebra import PlanEntry
from ..gitx import GitRepo
from .setup import install

STANDALONE_GIT = ".csvh/git"


def _clone(repo: Repo, dest: Path) -> Repo:
    """A local clone of repo in dest, nothing checked out; standalone stays standalone."""
    if repo.standalone:
        git_dir = dest / STANDALONE_GIT
        gitx.repo_clone_local(gitx.repo_git_dir(repo.git), git_dir, bare=True)
        gitx.run(GitRepo.at(dest, git_dir=git_dir, work_tree=dest), "config", "core.bare",
                 "false")
        return Repo.standalone_at(dest)
    gitx.repo_clone_local(repo.root, dest)
    return Repo(dest, GitRepo.at(dest))


def rebuild_into_clone(repo: Repo, entries: list[PlanEntry], plan_dir: Path, source: str,
                       clone: Path | None, *, plan_bytes: bytes, command: str,
                       dry: bool = False, encoding: str = UTF8,
                       install_command: list[str] | None = None,
                       foreign: Sequence[Foreign] = (),
                       prepare: Callable[[Repo], str] | None = None,
                       finish: Callable[[Repo], None] | None = None,
                       detail: bool = False) -> Rebuilt:
    """Rebuild the current branch from plan entries into a new clone at ``clone``.

    The repository itself is never changed. ``dry`` works in a temporary clone
    and removes it. ``clone`` must not exist yet; if the rebuild fails, it is
    removed again. A rebuild that changed the history ends with a rebuild
    record (``command``, the plan ``source`` and its bytes ``plan_bytes``).

    For ``csvh merge``: ``foreign`` entries of the other branch are merged in;
    ``prepare`` may add commits on top of the clone's tip first and returns the
    commit to build on (they count as inserted in the record); ``finish`` runs
    in the checked-out clone at the end. ``detail``: keep every override, not
    only their counts (``--overrides``).
    """
    branch = gitx.rev_branch(repo.git)
    if branch is None:
        raise DomainError("HEAD is detached; check out the branch to rebuild")
    if clone is None and not dry:
        raise DomainError("--clone DIR is required")
    if dry:
        target = Path(tempfile.mkdtemp(prefix="csvh-rebuild-")) / "clone"
    else:
        target = Path(clone).resolve()                           # type: ignore[arg-type]
        if target.exists():
            raise DomainError(f"{clone} exists already; the clone needs a new folder")
    work = None
    ok = False
    try:
        work = _clone(repo, target)
        old_tip = gitx.rev_head(work.git)
        head = prepare(work) if prepare is not None else None
        result = rebuild_history(work, entries, plan_dir, source, encoding, list(foreign), head,
                                 detail)
        if head is not None and head != old_tip and old_tip is not None:
            added = set(gitx.run_text(work.git, "rev-list", f"{old_tip}..{head}").split())
            result = dataclasses.replace(
                result, old_tip=old_tip,
                commits=[(None if o in added else o, n, s) for o, n, s in result.commits])
        if not dry and result.tip != result.old_tip:
            result = record_rebuild(work, result, command=command, branch=branch,
                                    plan_file=source, plan_bytes=plan_bytes)
        if not dry:
            gitx.rev_set_branch(work.git, branch, result.tip)
            gitx.run(work.git, "checkout", "--quiet", "--force", branch)
            (work.csvh_dir / "inbox").mkdir(parents=True, exist_ok=True)   # ignored: not cloned
            if install_command is not None:
                install(work, install_command)
            if finish is not None:
                finish(work)
            ok = True
        return result
    finally:
        if work is not None:
            work.close()
        if not ok:
            shutil.rmtree(target.parent if dry else target, ignore_errors=True)


def history_rebuild(repo: Repo, plan: Path, clone: Path | None, *, dry: bool = False,
                    encoding: str = UTF8, source: str | None = None,
                    install_command: list[str] | None = None, detail: bool = False) -> Rebuilt:
    """``csvh history rebuild --plan P --clone DIR``: file sources are relative to P."""
    source = source or str(plan)
    entries = read_plan(plan, source)
    return rebuild_into_clone(repo, entries, plan.resolve().parent, source, clone,
                              plan_bytes=plan.read_bytes(), command="history rebuild",
                              dry=dry, encoding=encoding, install_command=install_command,
                              detail=detail)
