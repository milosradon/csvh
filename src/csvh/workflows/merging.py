"""Resolving the conflicts a key-aware merge left in .csvh/conflicts/."""

from __future__ import annotations

from .. import gitx
from ..algebra import rows_merge_apply_resolutions, rows_merge_read_resolutions
from ..csvio import read_csv_path
from ..domain import DomainError, Repo


def resolve(repo: Repo, name: str | None = None, side: str | None = None) -> list[str]:
    """Apply the decisions of a table's conflict file, stage the table, delete the file.

    Without a name, every table with a conflict file is resolved. ``side``
    (``ours``/``theirs``) decides every conflict whose ``_resolved`` is empty.
    """
    reg = repo.registry(write=True)
    if name is not None:
        specs = [reg.select(name)]
    else:
        specs = sorted((s for s in reg.tables.values() if repo.conflict_file(s.name).exists()),
                       key=lambda s: s.name)
        if not specs:
            raise DomainError("no table has merge conflicts")
    msgs = []
    for spec in specs:
        cf = repo.conflict_file(spec.name)
        if not cf.exists():
            hint = (f"; it is unmerged: fix {spec.path} and 'git add' it"
                    if gitx.index_is_unmerged(repo.git, spec.path) else "")
            raise DomainError(f"table {spec.name} has no conflict file{hint}")
        if not repo.has_conflicts(spec):
            cf.unlink()
            msgs.append(f"{spec.name}: no merge in progress; removed the leftover conflict file")
            continue
        source = f"{repo.csvh_dir.name}/conflicts/{cf.name}"
        with read_csv_path(cf) as (header, rows):
            rows = list(rows)
            res = rows_merge_read_resolutions(spec.schema, header, rows, side, source=source)
        store = repo.table_storage(spec)
        store.write_working(rows_merge_apply_resolutions(spec.schema, store.read_working(), res))
        gitx.git_add(repo.git, spec.path)
        cf.unlink()
        msgs.append(f"{spec.name}: resolved {len(rows)} conflict(s); staged {spec.path}")
    return msgs
