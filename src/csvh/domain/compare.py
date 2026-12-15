"""Comparing two histories of a table by content."""

from __future__ import annotations

from dataclasses import dataclass, field

from .. import gitx
from .repo import Repo


@dataclass(frozen=True)
class State:
    commit: str
    date: str
    subject: str
    content: str | None     # content id; None while the table doesn't exist


@dataclass
class Comparison:
    a: list[State]
    b: list[State]
    common: int                                   # length of the shared prefix of states
    shared_later: list[tuple[State, State]] = field(default_factory=list)

    @property
    def identical(self) -> bool:
        return self.common == len(self.a) == len(self.b)

    @property
    def final_equal(self) -> bool:
        return bool(self.a and self.b and self.a[-1].content == self.b[-1].content)


def content_states(repo: Repo, name: str, rev: str) -> list[State]:
    """The table's successive contents along rev's first-parent history."""
    out: list[State] = []
    prev: object = object()
    for e in gitx.git_log(repo.git, gitx.rev_resolve(repo.git, rev)):
        cid = repo.content_id(name, e.commit)
        if cid is not None and cid != prev:
            out.append(State(e.commit, e.date, e.subject, cid))
        prev = cid
    return out


def compare(repo: Repo, name: str, rev_a: str, rev_b: str) -> Comparison:
    a, b = content_states(repo, name, rev_a), content_states(repo, name, rev_b)
    n = 0
    while n < len(a) and n < len(b) and a[n].content == b[n].content:
        n += 1
    first_b: dict[str | None, State] = {}
    for s in b[n:]:
        first_b.setdefault(s.content, s)
    shared = [(s, first_b[s.content]) for s in a[n:] if s.content in first_b]
    return Comparison(a, b, n, shared)
