"""``csvh check`` and the git hooks that run it."""

from __future__ import annotations

from collections.abc import Iterable

from ..domain import Problem, Repo, check_commits, check_staged
from ..gitx import ZERO


def check(repo: Repo, revs: list[str]) -> list[Problem]:
    return check_commits(repo, revs)


def pre_commit(repo: Repo) -> list[Problem]:
    return check_staged(repo)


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
