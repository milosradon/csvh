"""Deliveries: apply, the row commands, snapshot and commit; showing a delivery."""

from __future__ import annotations

import dataclasses
from datetime import datetime
from pathlib import Path

from .. import gitx
from ..algebra import PATCH, SNAPSHOT, DeliveryRecord, date_format, rows_diff_summarize
from ..csvio import UTF8
from ..domain import (COMMANDS, WORKING, DomainError, Prepared, Repo, TableSpec, delivered, diff,
                      find_delivery, prepare, record_files, require_date, snapshot_source)
from .common import Undo, require_committed_and_clean


def deliver(repo: Repo, name: str | None, command: str, data: bytes, filename: str, *,
            label: str = "", message: str | None = None, dry: bool = False,
            want_changes: bool = False, inbox_file: Path | None = None,
            encoding: str = UTF8, date: datetime | None = None, from_rev: str | None = None
            ) -> tuple[Prepared, str | None]:
    """Apply a delivered file as exactly one commit (or only compute it with dry).

    Returns the prepared delivery and the new commit (None for dry runs).
    ``encoding`` is the delivered file's; warnings about it are in ``Prepared.warnings``.
    ``date`` is the date the data is from: it dates the commit and is the record's ``as_of``.
    ``from_rev`` (snapshot only, docs/plan.md 5): deliver the table's state at that
    revision instead of ``data``; the record keeps the commit, the message a trailer.
    """
    if command not in COMMANDS:
        raise DomainError(f"unknown delivery command: {command}")
    spec = repo.registry(write=True).select(name)
    require_committed_and_clean(repo, spec)
    if repo.has_conflicts(spec):
        raise DomainError(f"table {spec.name} has unresolved merge conflicts")
    from_commit = trailer = ""
    subject = f"{command} {Path(filename).name}" if filename else command
    if from_rev is not None:
        if command != SNAPSHOT:
            raise DomainError("--from works only with snapshot")
        data, filename, from_commit = snapshot_source(repo, spec, from_rev)
        label, encoding = label or from_rev, UTF8      # a canonical blob is UTF-8
        subject = f"snapshot {spec.name} from {from_rev}"
        trailer = f"\n\nSnapshot-From: {from_commit} ({from_rev})"
    as_of = ""
    if date is not None:
        require_date(repo, spec, date)
        as_of = date_format(date)
    working = repo.root / spec.path
    tmp = None if dry else working.with_name(working.name + ".csvh-new")
    try:
        p = prepare(repo, spec, command, data, filename, label,
                    collect_changes=want_changes, write_to=tmp, encoding=encoding,
                    as_of=as_of, from_commit=from_commit)
        if dry:
            return p, None
        files = record_files(repo, p)
        msg = (message or f"{subject}: {p.summary}") + trailer
        with Undo(repo, spec.path, *files):
            tmp.replace(working)  # type: ignore[union-attr]
            for path, content in files.items():
                (repo.root / path).parent.mkdir(parents=True, exist_ok=True)
                (repo.root / path).write_bytes(content)
            gitx.git_add(repo.git, spec.path, *files)
            commit = gitx.git_commit_only(repo.git, msg, spec.path, *files, date=as_of or None)
    finally:
        if tmp is not None and tmp.exists():
            tmp.unlink()
    rel = repo.inbox_rel(inbox_file) if inbox_file is not None else None
    if rel is not None:
        inbox_file.replace(repo.applied_target(rel))  # type: ignore[union-attr]
    return p, commit


def delivery_show(repo: Repo, ident: str):
    """(spec, header, rows) of a delivered change set, rebuilt from history."""
    return delivered(repo, find_delivery(repo, ident))


def _changed(repo: Repo, spec: TableSpec) -> bool:
    """Whether the table's working file differs from HEAD in its rows."""
    return not rows_diff_summarize(diff(repo, spec.name, "HEAD", WORKING)).empty


def commit_edits(repo: Repo, names: list[str], every: bool = False, *, label: str = "",
                 message: str | None = None, dry: bool = False, want_changes: bool = False,
                 date: datetime | None = None, group: bool = False
                 ) -> list[tuple[Prepared, str | None]]:
    """``csvh commit``: deliver the working files' edits as patches, one commit per table.

    ``names``: the tables to commit; none means the one changed table, and
    with several changed tables they must be named or ``every`` given
    (docs/plan.md, 5e). ``group`` (``csvh group-commit``): one commit for all
    of them, by default every changed table. Every table is checked before
    anything is written; if a commit fails, the commits made so far are
    undone and the working files, records and index restored. Returns
    (prepared, commit) per table, commit None for dry runs.
    """
    reg = repo.registry(write=True)
    if names and every:
        raise DomainError("give -t or --all, not both")
    if names:
        specs = [reg.select(n) for n in dict.fromkeys(names)]
        for spec in specs:
            _require_editable(repo, spec)
            if not _changed(repo, spec):
                raise DomainError(f"table {spec.name} has no changes to commit")
    else:
        specs = [spec for spec in reg.tables.values()
                 if (repo.root / spec.path).exists() and _changed(repo, spec)]
        for spec in specs:
            _require_editable(repo, spec)
        if not specs:
            raise DomainError("no table has changes to commit")
        if len(specs) > 1 and not every and not group:
            raise DomainError(
                f"{len(specs)} tables changed ({', '.join(s.name for s in specs)}): name them "
                f"with -t or use --all for one commit each, or use 'csvh group-commit' for "
                f"one commit")
    specs.sort(key=lambda spec: spec.name)
    as_of = ""
    if date is not None:
        for spec in specs:
            require_date(repo, spec, date)
        as_of = date_format(date)

    prepared: list[tuple[Prepared, Path | None]] = []
    try:
        for spec in specs:
            working = repo.root / spec.path
            data = working.read_bytes()
            tmp = None if dry else working.with_name(working.name + ".csvh-new")
            p = prepare(repo, spec, SNAPSHOT, data, spec.path, label or "edit",
                        collect_changes=want_changes, write_to=tmp, as_of=as_of)
            p = dataclasses.replace(p, record=DeliveryRecord(PATCH, p.record.provenance))
            prepared.append((p, tmp))
        if dry:
            return [(p, None) for p, _ in prepared]
        return _commit_patches(repo, prepared, message, as_of, group)
    finally:
        for _, tmp in prepared:
            if tmp is not None and tmp.exists():
                tmp.unlink()


def _require_editable(repo: Repo, spec: TableSpec) -> None:
    head = gitx.rev_head(repo.git)
    if not head or repo.content_id(spec.name, head) is None:
        raise DomainError(f"table {spec.name} is not committed yet")
    if repo.has_conflicts(spec):
        raise DomainError(f"table {spec.name} has unresolved merge conflicts")


def _commit_patches(repo: Repo, prepared: list[tuple[Prepared, Path | None]],
                    message: str | None, as_of: str, group: bool = False
                    ) -> list[tuple[Prepared, str | None]]:
    """One commit per prepared patch, or one for all (``group``); all of them or none."""
    git = repo.git
    old_head = gitx.rev_head(git)
    files = [record_files(repo, p) for p, _ in prepared]
    paths = [p.spec.path for p, _ in prepared] + [f for fs in files for f in fs]
    out: list[tuple[Prepared, str | None]] = []
    undo = Undo(repo, *paths)
    try:
        for (p, tmp), fs in zip(prepared, files):
            tmp.replace(repo.root / p.spec.path)          # type: ignore[union-attr]
            for path, content in fs.items():
                (repo.root / path).parent.mkdir(parents=True, exist_ok=True)
                (repo.root / path).write_bytes(content)
            gitx.git_add(git, p.spec.path, *fs)
            if group:
                continue
            msg = message or f"patch {p.spec.name}: {p.summary}"
            out.append((p, gitx.git_commit_only(git, msg, p.spec.path, *fs,
                                                date=as_of or None)))
        if group:
            msg = message or (f"patch {', '.join(p.spec.name for p, _ in prepared)}: " +
                              "; ".join(f"{p.spec.name} {p.summary}" for p, _ in prepared))
            commit = gitx.git_commit_only(git, msg, *paths, date=as_of or None)
            out = [(p, commit) for p, _ in prepared]
    except BaseException:
        if gitx.rev_head(git) != old_head:
            gitx.run(git, "reset", "--soft", "-q", old_head)   # type: ignore[arg-type]
        undo.__exit__(Exception, None, None)
        raise
    return out
