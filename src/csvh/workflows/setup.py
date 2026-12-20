"""``csvh install`` and table management: create, rm, mv, tables."""

from __future__ import annotations

import dataclasses
import shlex
from pathlib import Path

from .. import gitx
from ..algebra import Schema
from ..csvio import UTF8, CsvFormatError, read_header, to_bytes
from ..domain import (ATTRIBUTES, GITIGNORE, INSTALL_KEY, INSTALL_LEVEL, TABLES, DomainError,
                      Repo, TableSpec, check_name, check_path, require_install_level)
from .common import Undo, require_committed_and_clean

HOOK_MARKER = "# installed by csvh"
HOOKS = ("pre-commit", "post-merge", "pre-push")


def install(repo: Repo, command: list[str]) -> list[str]:
    """Register filter, diff and merge drivers and hooks in this clone. Returns messages.

    Refuses a clone set up by a newer csvh, whose drivers this one may not match.
    """
    require_install_level(repo.install_level(recorded=True))
    cmd = " ".join(shlex.quote(c) for c in command)
    git = repo.git
    gitx.git_config_set(git, "filter.csvh.clean", f"{cmd} filter-clean %f")
    gitx.git_config_set(git, "filter.csvh.smudge", "cat")       # required needs an explicit smudge
    gitx.git_config_set(git, "filter.csvh.required", "true")
    gitx.git_config_set(git, "diff.csvh.command", f"{cmd} diff-driver")
    gitx.git_config_set(git, "merge.csvh.name", "csvh: merge tables by key")
    gitx.git_config_set(git, "merge.csvh.driver", f"{cmd} merge-driver %O %A %B %P")
    gitx.git_config_set(git, "merge.csvh-registry.name", "csvh: merge .csvh/tables.json")
    gitx.git_config_set(git, "merge.csvh-registry.driver",
                        f"{cmd} merge-registry %O %A %B %P")
    gitx.git_config_set(git, INSTALL_KEY, str(INSTALL_LEVEL))
    msgs = ["registered the csvh filter, diff and merge drivers in the git config"]
    hooks = gitx.repo_path(git, "hooks")
    hooks.mkdir(parents=True, exist_ok=True)
    for name in HOOKS:
        p = hooks / name
        if p.exists() and HOOK_MARKER not in p.read_text(errors="replace"):
            msgs.append(f"warning: {p} exists and was not written by csvh; "
                        f"add '{cmd} hook {name} \"$@\"' to it yourself")
            continue
        p.write_text(f"#!/bin/sh\n{HOOK_MARKER}, level {INSTALL_LEVEL}\n"
                     f"exec {cmd} hook {name} \"$@\"\n")
        p.chmod(0o755)
        msgs.append(f"installed the {name} hook")
    return msgs


def init(root: Path, command: list[str]) -> tuple[Repo, list[str]]:
    """Set up csvh in root, then install the drivers and hooks.

    Inside a git work tree: prepare .csvh/ (ignore file, inbox) at its top,
    committing nothing. Elsewhere: create a standalone repository.
    """
    root = Path(root)
    if root.exists() and gitx.repo_toplevel(root.resolve()) is not None:
        repo = Repo.init_in_git(root)
        msgs = [f"prepared {repo.csvh_dir} (put incoming files into .csvh/inbox/); "
                "it is committed with the first 'csvh create'"]
    else:
        repo = Repo.init_standalone(root)
        msgs = [f"initialized a standalone csvh repository in {repo.root} "
                f"(git dir: .csvh/git; use 'csvh git ...' for git commands)"]
    return repo, msgs + install(repo, command)


def create_table(repo: Repo, file: Path, key: list[str], columns: list[str] | None = None,
                 like: Path | None = None, encoding: str = UTF8, name: str | None = None,
                 message: str | None = None, install_command: list[str] | None = None,
                 keep_originals: bool = False) -> tuple[TableSpec, list[str]]:
    """Define an empty table at ``file``, in one commit (docs/plan.md, 4b).

    The columns are given (``columns``) or taken from the header of ``like``,
    read in ``encoding``; its rows are ignored. The file must not exist yet:
    rows arrive by deliveries, the first one included. Returns the table and messages.
    """
    path = repo.rel(file)
    check_path(path)
    name = name or Path(path).stem
    check_name(name)
    if (columns is None) == (like is None):
        raise DomainError("give the columns with --columns or --like, not both")
    if (repo.root / path).exists():
        raise DomainError(f"{path} already exists; create writes a new, empty table. To "
                          f"track the file, move it away, create the table and deliver the "
                          f"file with 'csvh snapshot'")
    if like is not None:
        try:
            header = list(read_header(like, encoding, str(like)))
        except CsvFormatError as e:
            raise DomainError(str(e)) from None
        if not header:
            raise DomainError(f"{like} is empty; it needs a header row")
    else:
        header = [c.strip() for c in columns or []]
        if not header or any(not c for c in header):
            raise DomainError("--columns needs comma separated, non-empty column names")
    missing = [k for k in key if k not in header]
    if missing:
        raise DomainError(f"key column(s) not among the columns: {', '.join(missing)}")
    dups = sorted({c for c in header if header.count(c) > 1})
    if dups:
        raise DomainError(f"duplicate column name(s): {', '.join(dups)}")
    schema = Schema.of(header, key)
    spec, msgs = _commit_new_table(repo, path, name, schema, keep_originals, message,
                                   install_command)
    msgs.append(f"created table {name} ({path}, columns: {', '.join(spec.columns)}; key: "
                f"{', '.join(spec.key) or 'none'}); fill it with a delivery, e.g. "
                f"'csvh snapshot -t {name} --file FILE'")
    return spec, msgs


def _commit_new_table(repo: Repo, path: str, name: str, schema: Schema, keep_originals: bool,
                      message: str | None, install_command: list[str] | None
                      ) -> tuple[TableSpec, list[str]]:
    spec = TableSpec(name, path, schema.key, schema.columns, keep_originals=keep_originals)
    reg = repo.registry(write=True)
    reg.add(spec)

    msgs = []
    level = repo.install_level()
    if level is None or level < INSTALL_LEVEL:
        if install_command is None:
            raise DomainError("csvh drivers not installed in this clone; run 'csvh install'")
        msgs += install(repo, install_command)
    with Undo(repo, TABLES, GITIGNORE, ATTRIBUTES, path):
        repo.save_registry(reg)
        repo.add_attribute(path)
        working = repo.root / path
        working.parent.mkdir(parents=True, exist_ok=True)
        working.write_bytes(to_bytes(schema.columns, []))
        gitx.git_add(repo.git, TABLES, GITIGNORE, ATTRIBUTES)
        # a file git has seen before must be re-filtered under its new attributes
        gitx.git_add(repo.git, path, renormalize=gitx.index_has(repo.git, path))
        gitx.git_commit_only(repo.git, message or f"csvh: create table {name}",
                             TABLES, GITIGNORE, ATTRIBUTES, path)
    return spec, msgs


def remove_table(repo: Repo, name: str | None, message: str | None = None) -> TableSpec:
    """Stop tracking a table; its csv stays in git as a plain file."""
    reg = repo.registry(write=True)
    spec = reg.remove(reg.select(name).name)
    with Undo(repo, TABLES, ATTRIBUTES):
        repo.save_registry(reg)
        repo.remove_attribute(spec.path)
        gitx.git_add(repo.git, TABLES, ATTRIBUTES)
        gitx.git_commit_only(repo.git, message or f"csvh: remove table {spec.name}",
                             TABLES, ATTRIBUTES)
    return spec


def move_table(repo: Repo, name: str | None, new_path: Path, message: str | None = None
               ) -> TableSpec:
    """Move or rename a table's working file, in one commit."""
    reg = repo.registry(write=True)
    spec = reg.select(name)
    new = repo.rel(new_path)
    check_path(new)
    if (repo.root / new).exists():
        raise DomainError(f"{new} already exists")
    if reg.by_path(new):
        raise DomainError(f"{new} is already a table")
    require_committed_and_clean(repo, spec)
    moved = dataclasses.replace(spec, path=new)
    reg.tables[spec.name] = moved
    with Undo(repo, TABLES, ATTRIBUTES) as undo:
        (repo.root / new).parent.mkdir(parents=True, exist_ok=True)
        undo.moved = (spec.path, new)
        gitx.git_mv(repo.git, spec.path, new)
        repo.save_registry(reg)
        repo.remove_attribute(spec.path)
        repo.add_attribute(new)
        gitx.git_add(repo.git, TABLES, ATTRIBUTES, new)
        gitx.git_commit_only(repo.git, message or f"csvh: move table {spec.name} to {new}",
                         TABLES, ATTRIBUTES, spec.path, new)
    return moved


def list_tables(repo: Repo) -> list[TableSpec]:
    return sorted(repo.registry().tables.values(), key=lambda t: t.name)
