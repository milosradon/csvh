"""A typed wrapper around the git binary. Knows nothing about tables."""

from __future__ import annotations

import atexit
import os
import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from .errors import GitError

ZERO = "0" * 40
# Variables that would point git at another repository. GIT_INDEX_FILE is kept on
# purpose: hooks (e.g. pre-commit during `git commit -a`) run with a temporary index.
_STRIP_ENV = ("GIT_DIR", "GIT_WORK_TREE", "GIT_OBJECT_DIRECTORY", "GIT_COMMON_DIR",
              "GIT_NAMESPACE", "GIT_PREFIX")


@dataclass(frozen=True)
class GitHunk:
    """One hunk of ``git diff -U0``: 1-based starts, lines without terminators."""

    old_start: int
    new_start: int
    removed: tuple[str, ...] = field(default=())
    added: tuple[str, ...] = field(default=())


@dataclass(frozen=True)
class LogEntry:
    commit: str
    date: str        # committer date, ISO 8601 strict
    subject: str
    parents: tuple[str, ...]


class _Batch:
    """A persistent ``git cat-file --batch`` (or --batch-check) process."""

    def __init__(self, git: "Git", check: bool):
        self.git, self.check = git, check
        self.proc: subprocess.Popen | None = None

    def _start(self) -> subprocess.Popen:
        if self.proc is None or self.proc.poll() is not None:
            mode = "--batch-check" if self.check else "--batch"
            self.proc = subprocess.Popen(["git", "cat-file", mode], cwd=self.git.cwd,
                                         env=self.git.env, stdin=subprocess.PIPE,
                                         stdout=subprocess.PIPE)
            atexit.register(self.close)
        return self.proc

    def query(self, spec: str) -> tuple[str, str, bytes | None] | None:
        """(object id, type, content or None for --batch-check); None if missing."""
        if "\n" in spec:
            raise GitError(f"invalid object name: {spec!r}")
        p = self._start()
        assert p.stdin and p.stdout
        p.stdin.write(spec.encode() + b"\n")
        p.stdin.flush()
        header = p.stdout.readline().decode()
        parts = header.split()
        if len(parts) != 3:              # "<spec> missing" / "ambiguous"
            return None
        oid, typ, size = parts
        if self.check:
            return oid, typ, None
        data = p.stdout.read(int(size))
        p.stdout.read(1)                 # trailing newline
        return oid, typ, data

    def close(self) -> None:
        if self.proc and self.proc.poll() is None:
            assert self.proc.stdin
            self.proc.stdin.close()
            self.proc.wait()
        self.proc = None


class Git:
    """Run git for one repository.

    ``cwd`` is where commands run (the work tree root). ``git_dir`` and
    ``work_tree`` are set only for repositories with a separate git dir
    (csvh's standalone mode).
    """

    def __init__(self, cwd: Path, git_dir: Path | None = None, work_tree: Path | None = None):
        self.cwd = Path(cwd)
        self.env = {k: v for k, v in os.environ.items() if k not in _STRIP_ENV}
        if git_dir is not None:
            self.env["GIT_DIR"] = str(git_dir)
        if work_tree is not None:
            self.env["GIT_WORK_TREE"] = str(work_tree)
        self._blobs = _Batch(self, check=False)
        self._ids = _Batch(self, check=True)

    @staticmethod
    def toplevel(cwd: Path) -> Path | None:
        """Root of the git work tree containing cwd, or None."""
        env = {k: v for k, v in os.environ.items() if k not in _STRIP_ENV}
        p = subprocess.run(["git", "rev-parse", "--show-toplevel"], cwd=cwd, env=env,
                           capture_output=True)
        return Path(p.stdout.decode().strip()) if p.returncode == 0 else None

    # ---- running ------------------------------------------------------------

    def run(self, *args: str, input: bytes | None = None, check: bool = True,
            env: dict[str, str] | None = None) -> subprocess.CompletedProcess:
        full_env = dict(self.env, **(env or {}))
        p = subprocess.run(["git", *args], cwd=self.cwd, input=input, env=full_env,
                           capture_output=True)
        if check and p.returncode != 0:
            err = p.stderr.decode(errors="replace").strip()
            raise GitError(f"git {args[0]} failed: {err}" if err else f"git {args[0]} failed")
        return p

    def passthrough(self, *args: str) -> int:
        """Run git with the terminal attached (for `csvh git ...`); returns its exit code."""
        return subprocess.run(["git", *args], cwd=self.cwd, env=self.env).returncode

    def out(self, *args: str, **kw) -> str:
        return self.run(*args, **kw).stdout.decode()

    def close(self) -> None:
        self._blobs.close()
        self._ids.close()

    # ---- objects ------------------------------------------------------------

    def object_id(self, spec: str) -> str | None:
        """Object id for ``rev``, ``rev:path`` or an id; None if it doesn't exist."""
        r = self._ids.query(spec)
        return r[0] if r else None

    def blob(self, spec: str) -> bytes | None:
        r = self._blobs.query(spec)
        if r is None:
            return None
        if r[1] != "blob":
            raise GitError(f"{spec} is a {r[1]}, not a blob")
        return r[2]

    def hash_object(self, data: bytes, write: bool = False) -> str:
        args = ["hash-object", "--stdin", "--no-filters"] + (["-w"] if write else [])
        return self.out(*args, input=data).strip()

    def resolve(self, rev: str) -> str:
        """Commit id for a revision; GitError if unknown."""
        p = self.run("rev-parse", "--verify", "--quiet", "--end-of-options", f"{rev}^{{commit}}",
                     check=False)
        if p.returncode != 0:
            raise GitError(f"unknown revision: {rev}")
        return p.stdout.decode().strip()

    def head(self) -> str | None:
        p = self.run("rev-parse", "--verify", "--quiet", "HEAD", check=False)
        return p.stdout.decode().strip() or None

    def rev_before(self, date: str, rev: str = "HEAD") -> str:
        """Last first-parent commit of rev at or before date."""
        sha = self.out("rev-list", "-1", "--first-parent", f"--before={date}", rev).strip()
        if not sha:
            raise GitError(f"no commit at or before {date}")
        return sha

    # ---- history & diffs ----------------------------------------------------

    def log(self, *revs: str, first_parent: bool = True) -> list[LogEntry]:
        """Commits of the revision range, oldest first."""
        args = ["log", "--reverse", "--format=%H%x00%cI%x00%P%x00%s"]
        if first_parent:
            args.append("--first-parent")
        out = self.out(*args, *revs, "--")
        entries = []
        for line in out.splitlines():
            sha, date, parents, subject = line.split("\x00", 3)
            entries.append(LogEntry(sha, date, subject, tuple(parents.split())))
        return entries

    def diff_hunks(self, old_blob: str, new_blob: str) -> list[GitHunk]:
        """Line diff of two blobs (``git diff -U0``), without drivers or textconv."""
        out = self.run("diff", "-U0", "--no-color", "--no-ext-diff", "--no-textconv",
                       "--no-renames", old_blob, new_blob).stdout.decode()
        return parse_unified(out)

    # ---- config, attributes, index ------------------------------------------

    def config_get(self, key: str) -> str | None:
        p = self.run("config", "--get", key, check=False)
        return p.stdout.decode().strip() if p.returncode == 0 else None

    def config_set(self, key: str, value: str) -> None:
        self.run("config", "--local", key, value)

    def var(self, name: str) -> str:
        return self.out("var", name).strip()

    def git_path(self, name: str) -> Path:
        p = Path(self.out("rev-parse", "--git-path", name).strip())
        return p if p.is_absolute() else self.cwd / p

    def is_ignored(self, path: Path) -> bool:
        return self.run("check-ignore", "-q", "--", str(path), check=False).returncode == 0

    def is_tracked(self, path: str) -> bool:
        return bool(self.out("ls-files", "--", path).strip())

    def add(self, *paths: str, renormalize: bool = False) -> None:
        self.run("add", *(["--renormalize"] if renormalize else []), "--", *paths)

    def mv(self, old: str, new: str) -> None:
        self.run("mv", "--", old, new)

    def commit_only(self, message: str, *paths: str) -> str:
        """Commit only the given paths (anything else staged stays staged)."""
        self.run("commit", "--quiet", "--only", "-m", message, "--", *paths)
        return self.head() or ""

    def merge_file(self, current: str, base: str, other: str) -> tuple[bytes, int]:
        """Line-based 3-way merge (``git merge-file -p``): (result, number of conflicts)."""
        p = self.run("merge-file", "-p", "-L", "ours", "-L", "base", "-L", "theirs",
                     current, base, other, check=False)
        if p.returncode > 127:
            err = p.stderr.decode(errors="replace").strip()
            raise GitError(f"git merge-file failed: {err}" if err else "git merge-file failed")
        return p.stdout, p.returncode

    def operation_in_progress(self) -> bool:
        """A merge, cherry-pick, revert or rebase is in progress."""
        return any(self.git_path(n).exists() for n in
                   ("MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "rebase-merge",
                    "rebase-apply"))

    def is_unmerged(self, path: str) -> bool:
        return bool(self.out("ls-files", "--unmerged", "--", path).strip())

    def staged_blob_id(self, path: str) -> str | None:
        out = self.out("ls-files", "--stage", "--", path).strip()
        return out.split()[1] if out else None

    def added_paths(self, revs: list[str], path: str, first_parent: bool = True
                    ) -> dict[str, list[str]]:
        """Files under ``path`` added by each commit of the range: {commit: [paths]}."""
        args = ["log", "--diff-filter=A", "--name-only", "--format=%x00%H", "--no-renames"]
        if first_parent:
            args.append("--first-parent")
        out = self.out(*args, *(revs or ["HEAD"]), "--", path)
        result: dict[str, list[str]] = {}
        for chunk in out.split("\x00")[1:]:
            lines = [ln for ln in chunk.splitlines() if ln.strip()]
            if lines:
                result[lines[0]] = lines[1:]
        return result

    def tree_paths(self, rev: str, path: str) -> list[str]:
        """Files under ``path`` in the tree of rev."""
        return self.out("ls-tree", "-r", "--name-only", rev, "--", path).split("\n")[:-1]

    def adding_commit(self, path: str, rev: str = "HEAD") -> str | None:
        """The commit that added ``path`` (as of rev)."""
        out = self.out("log", "--diff-filter=A", "-1", "--format=%H", rev, "--", path).strip()
        return out or None


_HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


def parse_unified(text: str) -> list[GitHunk]:
    """Parse the hunks of a unified diff of a single file."""
    hunks: list[GitHunk] = []
    cur: dict | None = None
    for line in text.split("\n"):
        m = _HUNK.match(line)
        if m:
            if cur:
                hunks.append(GitHunk(**cur))
            cur = {"old_start": int(m[1]), "new_start": int(m[3]), "removed": (), "added": ()}
        elif cur is not None and line.startswith("-"):
            cur["removed"] += (line[1:],)
        elif cur is not None and line.startswith("+"):
            cur["added"] += (line[1:],)
    if cur:
        hunks.append(GitHunk(**cur))
    return hunks
