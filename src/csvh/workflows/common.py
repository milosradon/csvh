"""Helpers shared by workflows."""

from __future__ import annotations

from .. import gitx
from ..algebra import rows_diff_summarize
from ..domain import WORKING, DomainError, Repo, TableSpec, diff


class Undo:
    """Roll back a table-management command whose commit failed.

    Restores the given files' contents, moves a moved table file back, and
    unstages everything the command staged.
    """

    def __init__(self, repo: Repo, *paths: str):
        self.repo = repo
        self.saved = {p: ((repo.root / p).read_bytes() if (repo.root / p).exists() else None)
                      for p in paths}
        self.moved: tuple[str, str] | None = None
        self.staged: set[str] = set(paths)

    def __enter__(self) -> "Undo":
        return self

    def __exit__(self, typ, exc, tb) -> bool:
        if typ is None:
            return False
        root, git = self.repo.root, self.repo.git
        if self.moved:
            old, new = self.moved
            if (root / new).exists() and not (root / old).exists():
                (root / new).rename(root / old)
            self.staged |= {old, new}
        for p, data in self.saved.items():
            if data is None:
                (root / p).unlink(missing_ok=True)
            else:
                (root / p).write_bytes(data)
        paths = sorted(self.staged)
        if gitx.rev_head(git):
            gitx.run(git, "reset", "-q", "--", *paths, check=False)
        else:
            gitx.run(git, "rm", "--cached", "-r", "-q", "--ignore-unmatch", "--", *paths,
                     check=False)
        return False


def require_committed_and_clean(repo: Repo, spec: TableSpec) -> None:
    head = gitx.rev_head(repo.git)
    if not head or repo.content_id(spec.name, head) is None:
        raise DomainError(f"table {spec.name} is not committed yet")
    if not (repo.root / spec.path).exists():
        raise DomainError(f"{spec.path} is missing")
    if not rows_diff_summarize(diff(repo, spec.name, "HEAD", WORKING)).empty:
        raise DomainError(f"table {spec.name} has uncommitted changes; commit or discard them first")


