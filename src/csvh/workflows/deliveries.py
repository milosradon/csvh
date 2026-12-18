"""Deliveries: apply, the row commands and snapshot; showing a delivery."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from .. import gitx
from ..algebra import SNAPSHOT, date_format
from ..csvio import UTF8
from ..domain import (COMMANDS, DomainError, Prepared, Repo, delivered, find_delivery, prepare,
                      record_files, require_date, snapshot_source)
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
