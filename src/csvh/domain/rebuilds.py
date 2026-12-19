"""Rebuild records: what a history rebuild replaced, and how (docs/plan.md, 5c step 8).

A rebuild that writes a clone ends with one more commit, ``csvh: rebuild
record``, which adds ``.csvh/rebuilds/<time>-<old tip>.json`` and the plan it
used next to it. The record maps every rewritten commit to its new id, so the
new history says that it was rewritten, from what, and how.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
from dataclasses import dataclass
from pathlib import Path

from .. import __version__, gitx
from ..algebra import Provenance
from .errors import DomainError
from .rebuild import Rebuilt
from .repo import CSVH, Repo

REBUILDS = f"{CSVH}/rebuilds"
REF_PREFIX = "refs/csvh/rebuilt/"


@dataclass(frozen=True)
class RebuildRecord:
    name: str                  # <time>-<old tip, 10 hex>
    commit: str                # the commit that added it (in the history it was read from)
    data: dict

    @property
    def tip(self) -> str:
        return self.data.get("tip", "")

    @property
    def rewritten(self) -> int:
        return sum(1 for c in self.data.get("commits", []) if c.get("old") and c.get("new"))


def record_name(rebuilt_at: str, old_tip: str) -> str:
    return f"{rebuilt_at.replace('-', '').replace(':', '')}-{old_tip[:10]}"


def record_rebuild(repo: Repo, result: Rebuilt, *, command: str, branch: str,
                   plan_file: str, plan_bytes: bytes) -> Rebuilt:
    """Commit the rebuild record on top of the rebuilt tip; point a ref at the old tip.

    Returns the result with the new tip and the record's name. Moves no branch.
    """
    git = repo.git
    rebuilt_at = Provenance.now()
    name = record_name(rebuilt_at, result.old_tip)
    record = {
        "command": command,
        "csvh": __version__,
        "rebuilt_at": rebuilt_at,
        "branch": branch,
        "old_tip": result.old_tip,
        "base": result.base,
        "tip": result.tip,
        "plan": {"file": plan_file, "sha256": hashlib.sha256(plan_bytes).hexdigest()},
        "entries": [{k: v for k, v in (("table", s.table), ("date", s.date),
                                       ("source", s.source), ("action", s.action),
                                       ("was", s.was), ("sha256", s.sha256),
                                       ("overrides", s.overrides.as_dict()
                                        if s.overrides else None)) if v}
                    for s in result.steps],
        "commits": [{"old": old, "new": new, "signed": signed}
                    for old, new, signed in result.commits],
    }
    data = (json.dumps(record, indent=2, ensure_ascii=False) + "\n").encode()
    tree = gitx.obj_tree_edit(git, result.tip, {
        f"{REBUILDS}/{name}.json": gitx.obj_blob_write(git, data),
        f"{REBUILDS}/{name}.plan.csv": gitx.obj_blob_write(git, plan_bytes)})
    message = (f"csvh: rebuild record\n\n{command}: {len(result.commits)} commit(s) mapped, "
               f"old tip {result.old_tip[:10]}\n").encode()
    tip = gitx.obj_commit_write(git, tree, (result.tip,), message,
                                gitx.obj_ident(git, "AUTHOR"), gitx.obj_ident(git, "COMMITTER"))
    gitx.rev_set_ref(git, REF_PREFIX + result.old_tip[:10], result.old_tip)
    return dataclasses.replace(result, tip=tip, record=name)


def _load(repo: Repo, commit: str, path: str) -> RebuildRecord:
    data = repo.objects.blob(f"{commit}:{path}")
    try:
        parsed = json.loads(data or b"")
    except ValueError as e:
        raise DomainError(f"{path}: not valid json ({e})") from None
    return RebuildRecord(Path(path).name[:-5], commit, parsed)


def rebuild_records(repo: Repo, rev: str = "HEAD") -> list[RebuildRecord]:
    """The rebuild records on rev's first-parent line, oldest first."""
    if gitx.rev_head(repo.git) is None:
        return []
    added = gitx.hist_added_paths(repo.git, [rev], REBUILDS)
    order = {c: i for i, c in enumerate(reversed(gitx.rev_first_parents(repo.git, rev)))}
    out = [_load(repo, commit, p) for commit, paths in added.items() for p in paths
           if p.endswith(".json") and commit in order]
    return sorted(out, key=lambda r: (order[r.commit], r.name))


def check_record(repo: Repo, rec: RebuildRecord, later: list[RebuildRecord]) -> list[str]:
    """What is wrong with a rebuild record, given the records added after it."""
    git, d = repo.git, rec.data
    msgs = []
    plan = repo.objects.blob(f"{rec.commit}:{REBUILDS}/{rec.name}.plan.csv")
    if plan is None:
        msgs.append("its plan file is missing")
    elif hashlib.sha256(plan).hexdigest() != d.get("plan", {}).get("sha256"):
        msgs.append("its plan file doesn't match the recorded hash")
    info = gitx.obj_commit_read(git, rec.commit)
    if not info.parents or info.parents[0] != rec.tip:
        # rewritten since: only a later rebuild may do that, and its record says so
        if not any(c.get("new") == rec.commit for r in later for c in r.data.get("commits", [])):
            msgs.append("its commit was rewritten without a rebuild record")
        return msgs
    line = set(gitx.rev_first_parents(git, rec.commit))
    base = d.get("base")
    if base and base not in line:
        msgs.append(f"its base {base[:10]} is not on the first-parent line")
    missing = [c["new"] for c in d.get("commits", []) if c.get("new") and c["new"] not in line]
    if missing:
        msgs.append(f"{len(missing)} new commit(s) not on the first-parent line, e.g. "
                    f"{missing[0][:10]}")
    old_tip = d.get("old_tip", "")
    if old_tip and gitx.rev_is_commit(git, old_tip):
        old_line = set(gitx.rev_first_parents(git, old_tip))
        if base and base not in old_line:
            msgs.append(f"its base {base[:10]} is not on the old tip's first-parent line")
        gone = [c["old"] for c in d.get("commits", []) if c.get("old") and c["old"] not in old_line]
        if gone:
            msgs.append(f"{len(gone)} old commit(s) not on the old tip's first-parent line, "
                        f"e.g. {gone[0][:10]}")
    return msgs
