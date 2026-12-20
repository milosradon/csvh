"""``csvh check`` and the git hooks that run it."""

from __future__ import annotations

from collections.abc import Iterable

from .. import gitx
from ..domain import REBASE_HINT, Problem, Repo, check_commits, check_merges, check_staged
from ..gitx import ZERO


def check(repo: Repo, revs: list[str]) -> list[Problem]:
    return check_commits(repo, revs)


def pre_commit(repo: Repo) -> list[Problem]:
    return check_staged(repo)


def post_merge(repo: Repo) -> list[Problem]:
    """After git made a merge commit: deliveries it left off the first-parent line."""
    head = gitx.rev_head(repo.git)
    if head is None or len(gitx.obj_commit_read(repo.git, head).parents) < 2:
        return []
    problems = check_merges(repo, [f"{head}^!"])
    if problems:
        rebase = all(REBASE_HINT in p.message for p in problems)
        then = ("rebase the branch onto this one and merge it fast-forward" if rebase
                else "run 'csvh merge <branch>'")
        problems.append(Problem(head[:10], "merge",
                                f"undo it with 'git reset --keep HEAD^', then {then}; until "
                                f"then 'csvh check' and the pre-push hook refuse it"))
    return problems


def pre_push(repo: Repo, remote: str, lines: Iterable[str]) -> list[Problem]:
    """Check the commits a push would send (git's pre-push stdin format)."""
    problems: list[Problem] = []
    for line in lines:
        parts = line.split()
        if len(parts) != 4:
            continue
        _, local_sha, _, remote_sha = parts
        if local_sha == ZERO:
            continue                                   # deleting a remote ref
        revs = ([local_sha, "--not", f"--remotes={remote}"] if remote_sha == ZERO
                else [f"{remote_sha}..{local_sha}"])
        problems += check_commits(repo, revs)
    return problems
