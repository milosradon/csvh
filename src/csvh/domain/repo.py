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


def attribute_line(path: str) -> str:
    return f"/{path} filter=csvh diff=csvh merge=csvh"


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
            if (d / CSVH / "HEAD").exists():
                raise DomainError(f"{d / CSVH} is a csvh v1 repository, which v2 doesn't read; "
                                  "remove it and add the tables again with 'csvh add'")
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
            raise DomainError(f"{root} is inside a git repository; "
                              "use 'csvh add' there instead of 'csvh init'")
        if (root / STANDALONE_GIT).exists() or (root / CSVH / "HEAD").exists():
            raise DomainError(f"a csvh repository already exists in {root}")
        root.mkdir(parents=True, exist_ok=True)
        repo = cls.standalone_at(root)
        repo.ensure_csvh_dir()           # .gitignore lists git/ before git sees it
        gitx.run(repo.git, "init", "-q", "-b", "main")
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

    def registry(self) -> Registry:
        p = self.root / TABLES
        return Registry.from_bytes(p.read_bytes() if p.exists() else None, TABLES)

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
        lines = self._attr_lines()
        if attribute_line(path) not in lines:
            lines.append(attribute_line(path))
            (self.root / ATTRIBUTES).write_text("".join(f"{line}\n" for line in lines))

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

    def schema(self, name: str) -> Schema:
        return self.registry().select(name).schema
