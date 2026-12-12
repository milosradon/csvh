"""Commit log and comparison of two histories by canonical table content."""

from __future__ import annotations

from dataclasses import dataclass, field

from .diff import diff_tables
from .store import Repo


@dataclass
class Entry:
    commit: str
    date: str
    message: str
    content: str  # blob id of canonical table.csv


def history(repo: Repo, rev: str) -> list[Entry]:
    """First-parent history of rev, oldest first."""
    sha = repo.resolve(rev)
    out = repo.git("log", "--first-parent", "--reverse", "--date=format:%Y-%m-%d %H:%M",
                   "--format=%H%x00%ad%x00%s", sha)
    entries = []
    for line in out.splitlines():
        commit, date, msg = line.split("\x00", 2)
        entries.append(Entry(commit, date, msg, ""))
    for e, cid in zip(entries, repo.content_ids([e.commit for e in entries])):
        e.content = cid
    return entries


def format_log(repo: Repo, rev: str) -> str:
    entries = history(repo, rev)
    lines = []
    prev = None
    for e in entries:
        t = repo.table_at(e.commit)
        if prev is None:
            stat = f"{len(t.rows)} rows"
        else:
            p = repo.table_at(prev)
            stat = diff_tables(p, t, repo.key_at(prev), repo.key_at(e.commit)).summary()
        lines.append(f"{e.commit[:10]}  {e.date}  {e.message}  [{stat}]")
        prev = e.commit
    return "\n".join(reversed(lines))


@dataclass
class Comparison:
    a: list[Entry]
    b: list[Entry]
    common: int                                   # length of shared content prefix
    shared_later: list[tuple[Entry, Entry]] = field(default_factory=list)

    @property
    def identical(self) -> bool:
        return self.common == len(self.a) == len(self.b)


def compare(repo: Repo, rev_a: str, rev_b: str) -> Comparison:
    a, b = history(repo, rev_a), history(repo, rev_b)
    n = 0
    while n < len(a) and n < len(b) and a[n].content == b[n].content:
        n += 1
    first_b = {}
    for e in b[n:]:
        first_b.setdefault(e.content, e)
    shared = [(e, first_b[e.content]) for e in a[n:] if e.content in first_b]
    return Comparison(a, b, n, shared)


def format_comparison(c: Comparison, name_a: str, name_b: str) -> str:
    def short(e: Entry) -> str:
        return f"{e.commit[:10]} {e.message}"

    lines = [f"{name_a}: {len(c.a)} commits, {name_b}: {len(c.b)} commits"]
    if c.identical:
        lines.append("histories are identical in content")
        return "\n".join(lines)
    if c.common:
        last = c.a[c.common - 1]
        same_commit = last.commit == c.b[c.common - 1].commit
        lines.append(f"common history: {c.common} state(s), last: {short(last)}"
                     + ("" if same_commit else " (same content, different commits)"))
    else:
        lines.append("no common initial state")
    only_a, only_b = len(c.a) - c.common, len(c.b) - c.common
    lines.append(f"diverged: {only_a} later state(s) in {name_a}, {only_b} in {name_b}")
    if c.shared_later:
        lines.append("same content reached on both sides after divergence:")
        for ea, eb in c.shared_later:
            lines.append(f"  {name_a} {short(ea)}  ==  {name_b} {short(eb)}")
    if c.a and c.b and c.a[-1].content == c.b[-1].content:
        lines.append("final states have identical content")
    return "\n".join(lines)
