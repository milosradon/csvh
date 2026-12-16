"""The repository context: work tree root, git, registry, stores."""

from __future__ import annotations

from pathlib import Path

from ..algebra import Schema
from .. import gitx
from ..gitx import GitRepo, ObjectReader
from ..store import FileTable
from .errors import DomainError
from .registry import Registry, TableSpec

CSVH = ".csvh"
TABLES = ".csvh/tables.json"
GITIGNORE = ".csvh/.gitignore"
ATTRIBUTES = ".gitattributes"
STANDALONE_GIT = ".csvh/git"
DELIVERIES = ".csvh/deliveries"
ORIGINALS = ".csvh/originals"
IGNORED_DIRS = ("conflicts/", "inbox/", "out/", "git/")
INSTALL_KEY = "csvh.install"         # git config: the install level (see editions.py)


def _refuse_v1(root: Path) -> None:
    if (root / CSVH / "HEAD").exists():
        raise DomainError(f"{root / CSVH} is a csvh v1 repository, which v2 doesn't read; "
                          "remove it and create the tables again with 'csvh create'")


def attribute_line(path: str) -> str:
    return f"/{path} filter=csvh diff=csvh merge=csvh"


REGISTRY_ATTRIBUTE = f"/{TABLES} merge=csvh-registry"
# one independent line per table: branches that add tables merge without conflicts
ATTRIBUTES_ATTRIBUTE = f"/{ATTRIBUTES} merge=union"


class Repo:
    """One csvh repository.

    ``git`` says which git repository to run commands for and never changes.
    ``objects`` holds persistent ``git cat-file`` processes: close the Repo when
    done, or use it as a context manager.
    """

    def __init__(self, root: Path, git: GitRepo, standalone: bool = False):
        self.root = Path(root).resolve()
        self.git = git
        self.objects = ObjectReader(git)
        self.standalone = standalone
        self._reg_cache: dict[str, Registry] = {}

    def close(self) -> None:
        self.objects.close()

    def __enter__(self) -> "Repo":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    @classmethod
    def standalone_at(cls, root: Path) -> "Repo":
        root = Path(root).resolve()
        return cls(root, GitRepo.at(root, git_dir=root / STANDALONE_GIT, work_tree=root), True)

    @classmethod
    def find(cls, cwd: Path | None = None) -> "Repo":
        """The closest repository above cwd: a standalone csvh root or a git work tree."""
        cwd = Path(cwd or Path.cwd()).resolve()
        for d in (cwd, *cwd.parents):
            _refuse_v1(d)
            if (d / STANDALONE_GIT / "HEAD").exists():
                return cls.standalone_at(d)
            if (d / ".git").exists():
                break
        top = gitx.repo_toplevel(cwd)
        if top is None:
            raise DomainError("not inside a git repository or a csvh repository; "
                              "run 'csvh init' to create a standalone one")
        return cls(top, GitRepo.at(top))

    @classmethod
    def init_standalone(cls, root: Path) -> "Repo":
        """Create a standalone repository: git dir in .csvh/git, work tree = root."""
        root = Path(root).resolve()
        if gitx.repo_toplevel(root) is not None:
            raise DomainError(f"{root} is inside a git repository; use Repo.init_in_git")
        _refuse_v1(root)
        if (root / STANDALONE_GIT).exists():
            raise DomainError(f"a csvh repository already exists in {root}")
        root.mkdir(parents=True, exist_ok=True)
        repo = cls.standalone_at(root)
        repo.ensure_csvh_dir()           # .gitignore lists git/ before git sees it
        gitx.run(repo.git, "init", "-q", "-b", "main")
        return repo

    @classmethod
    def init_in_git(cls, path: Path) -> "Repo":
        """Prepare .csvh/ at the top of the git work tree containing path.

        Creates .csvh/.gitignore and .csvh/inbox/; commits nothing. Running it
        again is harmless: it only adds what is missing.
        """
        top = gitx.repo_toplevel(Path(path).resolve())
        if top is None:
            raise DomainError(f"{path} is not inside a git repository")
        _refuse_v1(top)
        repo = cls(top, GitRepo.at(top))
        repo.ensure_csvh_dir()
        return repo

    # ---- paths ----------------------------------------------------------------

    @property
    def csvh_dir(self) -> Path:
        return self.root / CSVH

    def rel(self, path: Path | str) -> str:
        """Posix path relative to the root; error if outside the work tree."""
        p = Path(path)
        p = (p if p.is_absolute() else Path.cwd() / p).resolve()
        try:
            return p.relative_to(self.root).as_posix()
        except ValueError:
            raise DomainError(f"{path} is outside the work tree {self.root}") from None

    @property
    def inbox(self) -> Path:
        return self.csvh_dir / "inbox"

    def inbox_rel(self, path: Path | str) -> str | None:
        """Posix path of a file below .csvh/inbox/, outside applied/; else None."""
        try:
            rel = Path(path).resolve().relative_to(self.inbox.resolve())
        except ValueError:
            return None
        return None if rel.parts[:1] == ("applied",) else rel.as_posix()

    def applied_target(self, rel: str) -> Path:
        """A free path for an inbox file once applied: .csvh/inbox/applied/<rel>.

        An existing file of that name is never overwritten: ``x.csv`` becomes
        ``x-2.csv``, ``x-3.csv``, ...
        """
        target = self.inbox / "applied" / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        stem, suffix, n = target.stem, target.suffix, 2
        while target.exists():
            target = target.with_name(f"{stem}-{n}{suffix}")
            n += 1
        return target

    def conflict_file(self, name: str) -> Path:
        return self.csvh_dir / "conflicts" / f"{name}.csv"

    def has_conflicts(self, spec: TableSpec) -> bool:
        """The table has a conflict file from a merge that is still going on.

        A conflict file left over after ``git merge --abort`` (no operation in
        progress, table not unmerged) is stale; ``csvh resolve`` removes it.
        """
        return self.conflict_file(spec.name).exists() and (
            gitx.repo_busy(self.git) or gitx.index_is_unmerged(self.git, spec.path))

    # ---- registry -------------------------------------------------------------

    def registry(self, write: bool = False) -> Registry:
        """The work tree's registry; with ``write``, stop unless csvh may change its edition."""
        p = self.root / TABLES
        reg = Registry.from_bytes(p.read_bytes() if p.exists() else None, TABLES)
        if write:
            reg.require_writable()
        return reg

    def registry_at(self, rev: str) -> Registry:
        oid = self.objects.object_id(f"{rev}:{TABLES}")
        if oid is None:
            return Registry()
        if oid not in self._reg_cache:
            self._reg_cache[oid] = Registry.from_bytes(self.objects.blob(oid), f"{rev}:{TABLES}")
        return self._reg_cache[oid]

    def save_registry(self, reg: Registry) -> None:
        self.ensure_csvh_dir()
        (self.root / TABLES).write_bytes(reg.to_bytes())

    def ensure_csvh_dir(self) -> None:
        self.csvh_dir.mkdir(exist_ok=True)
        (self.csvh_dir / "inbox").mkdir(exist_ok=True)
        gi = self.root / GITIGNORE
        have = gi.read_text().splitlines() if gi.exists() else []
        missing = [d for d in IGNORED_DIRS if d not in have]
        if missing:
            gi.write_text("".join(f"{line}\n" for line in have + missing))

    # ---- .gitattributes -------------------------------------------------------

    def _attr_lines(self) -> list[str]:
        p = self.root / ATTRIBUTES
        return p.read_text().splitlines() if p.exists() else []

    def add_attribute(self, path: str) -> None:
        """The table's attribute line, and the lines for csvh's own files if missing."""
        lines = self._attr_lines()
        new = [a for a in (ATTRIBUTES_ATTRIBUTE, REGISTRY_ATTRIBUTE, attribute_line(path))
               if a not in lines]
        if new:
            (self.root / ATTRIBUTES).write_text("".join(f"{line}\n" for line in lines + new))

    def remove_attribute(self, path: str) -> None:
        lines = [line for line in self._attr_lines() if line != attribute_line(path)]
        (self.root / ATTRIBUTES).write_text("".join(f"{line}\n" for line in lines))

    # ---- tables ---------------------------------------------------------------

    def table_storage(self, spec: TableSpec, path: str | None = None) -> FileTable:
        if spec.storage != "file":
            raise DomainError(f"storage {spec.storage!r} is not implemented yet")
        return FileTable(self.git, self.objects, self.root, path or spec.path, spec.schema)

    def spec_at(self, name: str, rev: str) -> TableSpec | None:
        return self.registry_at(rev).tables.get(name)

    def content_id(self, name: str, rev: str) -> str | None:
        """Blob id of the table at rev, using the path recorded at that rev."""
        spec = self.spec_at(name, rev)
        return self.objects.object_id(f"{rev}:{spec.path}") if spec else None

    def drivers_installed(self) -> bool:
        return all(gitx.git_config_get(self.git, k) is not None
                   for k in ("filter.csvh.clean", "diff.csvh.command", "merge.csvh.driver"))

    def install_level(self, recorded: bool = False) -> int | None:
        """The level ``csvh install`` set up this clone with.

        None if the drivers are missing (or some of them); 0 if they were
        registered without a level. With ``recorded``, the level in the git
        config whether or not the drivers are there (None: no level).
        """
        v = gitx.git_config_get(self.git, INSTALL_KEY)
        if not recorded and not self.drivers_installed():
            return None
        if v is None:
            return None if recorded else 0
        try:
            return int(v)
        except ValueError:
            raise DomainError(f"git config {INSTALL_KEY} is not a number: {v!r}") from None

    def schema(self, name: str) -> Schema:
        return self.registry().select(name).schema
