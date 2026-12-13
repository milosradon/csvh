"""``csvh install`` and table management: add, rm, mv, tables."""

from __future__ import annotations

import dataclasses
import shlex
from pathlib import Path

from ..algebra import Schema, canonicalize, summarize
from ..csvio import read_csv_path
from ..domain import (ATTRIBUTES, GITIGNORE, TABLES, WORKING, DomainError, Repo, TableSpec,
                      check_name, check_path, diff)

HOOK_MARKER = "# installed by csvh"
HOOKS = ("pre-commit", "pre-push")


class _Undo:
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

    def __enter__(self) -> "_Undo":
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
        if git.head():
            git.run("reset", "-q", "--", *paths, check=False)
        else:
            git.run("rm", "--cached", "-r", "-q", "--ignore-unmatch", "--", *paths, check=False)
        return False


def _require_committed_and_clean(repo: Repo, spec: TableSpec) -> None:
    head = repo.git.head()
    if not head or repo.content_id(spec.name, head) is None:
        raise DomainError(f"table {spec.name} is not committed yet")
    if not (repo.root / spec.path).exists():
        raise DomainError(f"{spec.path} is missing")
    if not summarize(diff(repo, spec.name, "HEAD", WORKING)).empty:
        raise DomainError(f"table {spec.name} has uncommitted changes; commit or discard them first")


def install(repo: Repo, command: list[str]) -> list[str]:
    """Register filter, diff driver and hooks in this clone. Returns messages."""
    cmd = " ".join(shlex.quote(c) for c in command)
    git = repo.git
    git.config_set("filter.csvh.clean", f"{cmd} filter-clean %f")
    git.config_set("filter.csvh.smudge", "cat")       # required needs an explicit smudge
    git.config_set("filter.csvh.required", "true")
    git.config_set("diff.csvh.command", f"{cmd} diff-driver")
    msgs = ["registered the csvh filter and diff driver in .git/config"]
    hooks = git.git_path("hooks")
    hooks.mkdir(parents=True, exist_ok=True)
    for name in HOOKS:
        p = hooks / name
        if p.exists() and HOOK_MARKER not in p.read_text(errors="replace"):
            msgs.append(f"warning: {p} exists and was not written by csvh; "
                        f"add '{cmd} hook {name} \"$@\"' to it yourself")
            continue
        p.write_text(f"#!/bin/sh\n{HOOK_MARKER}\nexec {cmd} hook {name} \"$@\"\n")
        p.chmod(0o755)
        msgs.append(f"installed the {name} hook")
    return msgs


def init(root: Path, command: list[str]) -> tuple[Repo, list[str]]:
    """Create a standalone repository (no surrounding git repository)."""
    repo = Repo.init_standalone(root)
    msgs = [f"initialized a standalone csvh repository in {repo.root} "
            f"(git dir: .csvh/git; use 'csvh git ...' for git commands)"]
    return repo, msgs + install(repo, command)


def add_table(repo: Repo, file: Path, key: list[str], name: str | None = None,
              message: str | None = None, install_command: list[str] | None = None
              ) -> tuple[TableSpec, list[str]]:
    """Start tracking a csv file as a table, in one commit."""
    path = repo.rel(file)
    check_path(path)
    name = name or Path(path).stem
    check_name(name)
    if not (repo.root / path).is_file():
        raise DomainError(f"no such file: {path}")
    with read_csv_path(repo.root / path) as (header, rows):
        if not header:
            raise DomainError(f"{path} is empty; it needs at least a header row")
        missing = [k for k in key if k not in header]
        if missing:
            raise DomainError(f"key column(s) not in {path}: {', '.join(missing)}")
        schema = Schema.of(header, key)
        n = sum(1 for _ in canonicalize(schema, header, rows, what=path))
    spec = TableSpec(name, path, schema.key, schema.columns)
    reg = repo.registry()
    reg.add(spec)

    msgs = []
    if not repo.drivers_installed():
        if install_command is None:
            raise DomainError("csvh drivers not installed in this clone; run 'csvh install'")
        msgs += install(repo, install_command)
    with _Undo(repo, TABLES, GITIGNORE, ATTRIBUTES, path):
        repo.save_registry(reg)
        repo.add_attribute(path)
        repo.git.add(TABLES, GITIGNORE, ATTRIBUTES)
        # a file git has seen before must be re-filtered under its new attributes
        repo.git.add(path, renormalize=repo.git.is_tracked(path))
        repo.git.commit_only(message or f"csvh: add table {name}", TABLES, GITIGNORE,
                             ATTRIBUTES, path)
    msgs.append(f"added table {name} ({path}, {n} rows, key: "
                f"{', '.join(spec.key) or 'none'})")
    return spec, msgs


def remove_table(repo: Repo, name: str | None, message: str | None = None) -> TableSpec:
    """Stop tracking a table; its csv stays in git as a plain file."""
    reg = repo.registry()
    spec = reg.remove(reg.select(name).name)
    with _Undo(repo, TABLES, ATTRIBUTES):
        repo.save_registry(reg)
        repo.remove_attribute(spec.path)
        repo.git.add(TABLES, ATTRIBUTES)
        repo.git.commit_only(message or f"csvh: remove table {spec.name}", TABLES, ATTRIBUTES)
    return spec


def move_table(repo: Repo, name: str | None, new_path: Path, message: str | None = None
               ) -> TableSpec:
    """Move or rename a table's working file, in one commit."""
    reg = repo.registry()
    spec = reg.select(name)
    new = repo.rel(new_path)
    check_path(new)
    if (repo.root / new).exists():
        raise DomainError(f"{new} already exists")
    if reg.by_path(new):
        raise DomainError(f"{new} is already a table")
    _require_committed_and_clean(repo, spec)
    moved = dataclasses.replace(spec, path=new)
    reg.tables[spec.name] = moved
    with _Undo(repo, TABLES, ATTRIBUTES) as undo:
        (repo.root / new).parent.mkdir(parents=True, exist_ok=True)
        undo.moved = (spec.path, new)
        repo.git.mv(spec.path, new)
        repo.save_registry(reg)
        repo.remove_attribute(spec.path)
        repo.add_attribute(new)
        repo.git.add(TABLES, ATTRIBUTES, new)
        repo.git.commit_only(message or f"csvh: move table {spec.name} to {new}",
                             TABLES, ATTRIBUTES, spec.path, new)
    return moved


def list_tables(repo: Repo) -> list[TableSpec]:
    return sorted(repo.registry().tables.values(), key=lambda t: t.name)
