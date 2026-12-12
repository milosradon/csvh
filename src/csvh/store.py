"""The .csvh history store: a bare git repository driven via plumbing."""

from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path

from . import CsvhError
from .table import Table

CSVH_DIR = ".csvh"
CONFIG = "csvh.json"
TABLE_BLOB = "table.csv"
META_BLOB = "meta.json"
FORMAT = 1
DEFAULT_BRANCH = "main"

# Variables that would make git operate on some other repository/worktree.
_GIT_ENV_STRIP = ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY",
                  "GIT_COMMON_DIR", "GIT_NAMESPACE")


def _base_env() -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k not in _GIT_ENV_STRIP}
    env.setdefault("LC_ALL", "C")
    return env


def run_git(args: list[str], *, git_dir: Path | None = None, cwd: Path | None = None,
            input: bytes | None = None, env: dict[str, str] | None = None,
            check: bool = True) -> subprocess.CompletedProcess:
    full_env = _base_env()
    if git_dir is not None:
        full_env["GIT_DIR"] = str(git_dir)
    if env:
        full_env.update(env)
    proc = subprocess.run(["git", *args], cwd=cwd, input=input, env=full_env,
                          capture_output=True)
    if check and proc.returncode != 0:
        msg = proc.stderr.decode(errors="replace").strip()
        raise CsvhError(f"git {args[0]} failed: {msg}")
    return proc


class Repo:
    def __init__(self, root: Path):
        self.root = Path(root).resolve()
        self.git_dir = self.root / CSVH_DIR
        cfg_path = self.git_dir / CONFIG
        try:
            cfg = json.loads(cfg_path.read_text())
        except FileNotFoundError:
            raise CsvhError(f"not a csvh repository: {self.root}") from None
        self.table_rel: str = cfg["table"]
        self.key: list[str] = list(cfg.get("key", []))

    # ---- discovery / creation -----------------------------------------

    @classmethod
    def find(cls, start: Path | None = None) -> "Repo":
        here = Path(start or Path.cwd()).resolve()
        for d in (here, *here.parents):
            if (d / CSVH_DIR / CONFIG).is_file():
                return cls(d)
        raise CsvhError("not inside a csvh repository (no .csvh found); run 'csvh init'")

    @classmethod
    def init(cls, table_path: Path, key: list[str], columns: list[str] | None = None) -> "Repo":
        table_path = Path(table_path).resolve()
        root = table_path.parent
        git_dir = root / CSVH_DIR
        if (git_dir / CONFIG).exists():
            raise CsvhError(f"csvh repository already exists in {root}")

        if table_path.exists():
            table = Table.read(table_path)
            if columns:
                raise CsvhError("--columns is only allowed when the table file does not exist")
        else:
            if not columns:
                raise CsvhError(f"{table_path.name} does not exist; pass --columns to create it")
            table = Table(columns, [])
        missing = [k for k in key if k not in table.columns]
        if missing:
            raise CsvhError(f"key column(s) not in table: {', '.join(missing)}")
        dups = table.duplicate_keys(key)
        if dups:
            raise CsvhError(_dup_message(dups))

        run_git(["init", "--bare", "-q", "--initial-branch", DEFAULT_BRANCH, str(git_dir)])
        (git_dir / CONFIG).write_text(json.dumps({"table": table_path.name, "key": key}, indent=2) + "\n")
        _ignore_in_outer_repo(root)

        repo = cls(root)
        if not table_path.exists():
            table.write(table_path)
        repo.commit(table, "initial import" if table.rows else "create table")
        return repo

    # ---- git helpers --------------------------------------------------

    def git(self, *args: str, input: bytes | None = None, check: bool = True) -> str:
        return run_git(list(args), git_dir=self.git_dir, input=input,
                       env=self._ident_env(), check=check).stdout.decode()

    def _ident_env(self) -> dict[str, str]:
        if hasattr(self, "_ident"):
            return self._ident
        env: dict[str, str] = {}
        for var, cfg, fallback in (("NAME", "user.name", "csvh"),
                                   ("EMAIL", "user.email", "csvh@localhost")):
            if f"GIT_AUTHOR_{var}" in os.environ or f"GIT_COMMITTER_{var}" in os.environ:
                continue
            val = run_git(["config", cfg], git_dir=self.git_dir, check=False).stdout.decode().strip()
            if not val:
                env[f"GIT_AUTHOR_{var}"] = env[f"GIT_COMMITTER_{var}"] = fallback
        self._ident = env
        return env

    @property
    def table_path(self) -> Path:
        return self.root / self.table_rel

    def resolve(self, rev: str) -> str:
        out = run_git(["rev-parse", "--verify", "-q", f"{rev}^{{commit}}"],
                      git_dir=self.git_dir, check=False)
        if out.returncode != 0:
            raise CsvhError(f"unknown revision: {rev}")
        return out.stdout.decode().strip()

    def head(self) -> str | None:
        out = run_git(["rev-parse", "--verify", "-q", "HEAD"], git_dir=self.git_dir, check=False)
        return out.stdout.decode().strip() or None

    def current_branch(self) -> str | None:
        out = run_git(["symbolic-ref", "--short", "-q", "HEAD"], git_dir=self.git_dir, check=False)
        return out.stdout.decode().strip() or None

    # ---- content ------------------------------------------------------

    def working_table(self) -> Table:
        return Table.read(self.table_path)

    def table_at(self, rev: str) -> Table:
        sha = self.resolve(rev)
        data = run_git(["cat-file", "blob", f"{sha}:{TABLE_BLOB}"], git_dir=self.git_dir).stdout
        return Table.from_bytes(data, f"{rev}:{TABLE_BLOB}")

    def meta_at(self, rev: str) -> dict:
        sha = self.resolve(rev)
        return json.loads(self.git("cat-file", "blob", f"{sha}:{META_BLOB}"))

    def key_at(self, rev: str) -> list[str]:
        return list(self.meta_at(rev).get("key", []))

    def content_ids(self, commits: list[str]) -> list[str]:
        """Blob ids of table.csv for each commit (identical content <=> identical id)."""
        if not commits:
            return []
        data = "".join(f"{c}:{TABLE_BLOB}\n" for c in commits).encode()
        out = self.git("cat-file", "--batch-check=%(objectname)", input=data)
        return out.split()

    def is_dirty(self) -> bool:
        head = self.head()
        if head is None:
            return False
        if not self.table_path.exists():
            return True
        return self.working_table().canonical_bytes() != self.table_at(head).canonical_bytes()

    def require_clean(self, force: bool) -> None:
        if not force and self.is_dirty():
            raise CsvhError("working table has uncommitted changes (commit them or use --force)")

    # ---- writing ------------------------------------------------------

    def commit(self, table: Table, message: str) -> str | None:
        """Commit table; returns the new commit id, or None if nothing changed."""
        dups = table.duplicate_keys(self.key)
        if dups:
            raise CsvhError(_dup_message(dups))
        missing = [k for k in self.key if k not in table.columns]
        if missing:
            raise CsvhError(f"key column(s) missing from table: {', '.join(missing)}")

        table_blob = self.git("hash-object", "-w", "--stdin", input=table.canonical_bytes()).strip()
        meta = json.dumps({"format": FORMAT, "key": self.key}, sort_keys=True).encode() + b"\n"
        meta_blob = self.git("hash-object", "-w", "--stdin", input=meta).strip()
        tree_input = (f"100644 blob {meta_blob}\t{META_BLOB}\n"
                      f"100644 blob {table_blob}\t{TABLE_BLOB}\n").encode()
        tree = self.git("mktree", input=tree_input).strip()

        head = self.head()
        if head is not None and self.git("rev-parse", f"{head}^{{tree}}").strip() == tree:
            return None
        parents = ["-p", head] if head else []
        commit = self.git("commit-tree", tree, *parents, "-m", message).strip()
        ref = self.git("symbolic-ref", "-q", "HEAD", check=False).strip() or "HEAD"
        self.git("update-ref", "-m", f"csvh commit: {message}", ref, commit,
                 *([head] if head else []))
        return commit

    def branches(self) -> list[str]:
        out = self.git("for-each-ref", "--format=%(refname:short)", "refs/heads/")
        return out.split()

    def create_branch(self, name: str, start: str | None = None) -> None:
        if self.git("check-ref-format", "--branch", name, check=False).strip() != name:
            raise CsvhError(f"invalid branch name: {name}")
        if name in self.branches():
            raise CsvhError(f"branch already exists: {name}")
        start_sha = self.resolve(start or "HEAD")
        self.git("update-ref", f"refs/heads/{name}", start_sha, "0" * 40)

    def set_head_branch(self, name: str) -> None:
        if name not in self.branches():
            raise CsvhError(f"no such branch: {name}")
        self.git("symbolic-ref", "HEAD", f"refs/heads/{name}")

    def checkout_table(self, rev: str) -> None:
        self.table_at(rev).canonical().write(self.table_path)

    def fetch_other(self, path: Path) -> str:
        """Fetch branches of another csvh repo; returns the ref namespace prefix."""
        other = Repo.find(Path(path))
        name = re.sub(r"[^A-Za-z0-9._-]", "_", other.root.name) or "other"
        prefix = f"refs/csvh-remote/{name}"
        self.git("fetch", "-q", "--no-tags", str(other.git_dir), f"+refs/heads/*:{prefix}/*")
        return prefix


def _dup_message(dups: list[tuple[str, ...]]) -> str:
    shown = ", ".join("(" + ", ".join(d) + ")" for d in dups[:10])
    more = f" and {len(dups) - 10} more" if len(dups) > 10 else ""
    return f"duplicate key value(s): {shown}{more}"


def _ignore_in_outer_repo(root: Path) -> None:
    """If root is inside a git work tree, add .csvh/ to its top-level .gitignore."""
    proc = run_git(["rev-parse", "--show-toplevel"], cwd=root, check=False)
    if proc.returncode != 0:
        return
    top = Path(proc.stdout.decode().strip())
    gitignore = top / ".gitignore"
    entry = f"{CSVH_DIR}/"
    existing = gitignore.read_text() if gitignore.exists() else ""
    if entry in (line.strip() for line in existing.splitlines()):
        return
    sep = "" if not existing or existing.endswith("\n") else "\n"
    gitignore.write_text(f"{existing}{sep}{entry}\n")
