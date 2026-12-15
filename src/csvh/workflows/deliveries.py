"""Deliveries: apply, the row commands and snapshot; showing a delivery."""

from __future__ import annotations

from pathlib import Path

from .. import gitx
from ..csvio import UTF8
from ..domain import (COMMANDS, DomainError, Prepared, Repo, delivered, find_delivery, prepare,
                      record_files)
from .common import Undo, require_committed_and_clean


def deliver(repo: Repo, name: str | None, command: str, data: bytes, filename: str, *,
            label: str = "", message: str | None = None, dry: bool = False,
            want_changes: bool = False, inbox_file: Path | None = None,
            encoding: str = UTF8) -> tuple[Prepared, str | None]:
    """Apply a delivered file as exactly one commit (or only compute it with dry).

    Returns the prepared delivery and the new commit (None for dry runs).
    ``encoding`` is the delivered file's; warnings about it are in ``Prepared.warnings``.
    """
    if command not in COMMANDS:
        raise DomainError(f"unknown delivery command: {command}")
    spec = repo.registry(write=True).select(name)
    require_committed_and_clean(repo, spec)
    if repo.has_conflicts(spec):
        raise DomainError(f"table {spec.name} has unresolved merge conflicts")
    working = repo.root / spec.path
    tmp = None if dry else working.with_name(working.name + ".csvh-new")
    try:
        p = prepare(repo, spec, command, data, filename, label,
                    collect_changes=want_changes, write_to=tmp, encoding=encoding)
        if dry:
            return p, None
        files = record_files(repo, p)
        msg = message or f"{command} {Path(filename).name}: {p.summary}"
        with Undo(repo, spec.path, *files):
            tmp.replace(working)  # type: ignore[union-attr]
            for path, content in files.items():
                (repo.root / path).parent.mkdir(parents=True, exist_ok=True)
                (repo.root / path).write_bytes(content)
            gitx.git_add(repo.git, spec.path, *files)
            commit = gitx.git_commit_only(repo.git, msg, spec.path, *files)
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
