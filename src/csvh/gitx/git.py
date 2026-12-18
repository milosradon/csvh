"""A typed wrapper around the git binary. Knows nothing about tables.

``GitRepo`` is immutable: it only says which repository to run git for, and
every function here that takes one is stateless. The only stateful object is
``ObjectReader``, which owns long-running ``git cat-file`` processes and must
be closed (use it as a context manager).

Naming: thin wrappers of one git command are named after it (``git_add`` for
``git add``); the other functions are named by what they answer and prefixed
by group: ``run_``, ``repo_``, ``rev_``, ``index_``, ``hist_``, ``tree_``, ``diff_``,
``obj_`` (writing objects without a working tree).
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType

from .errors import GitError

ZERO = "0" * 40
# Variables that would point git at another repository. GIT_INDEX_FILE is kept on
# purpose: hooks (e.g. pre-commit during `git commit -a`) run with a temporary index.
_STRIP_ENV = ("GIT_DIR", "GIT_WORK_TREE", "GIT_OBJECT_DIRECTORY", "GIT_COMMON_DIR",
              "GIT_NAMESPACE", "GIT_PREFIX")


def _clean_env() -> dict[str, str]:
    return {k: v for k, v in os.environ.items() if k not in _STRIP_ENV}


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


@dataclass(frozen=True)
class GitRepo:
    """Which repository git runs for: configuration only, no state.

    ``cwd`` is where commands run (the work tree root). A separate git dir and
    work tree (csvh's standalone mode) are passed through ``env``.
    """

    cwd: Path
    env: Mapping[str, str]

    @classmethod
    def at(cls, cwd: Path, git_dir: Path | None = None,
           work_tree: Path | None = None) -> "GitRepo":
        env = _clean_env()
        if git_dir is not None:
            env["GIT_DIR"] = str(git_dir)
        if work_tree is not None:
            env["GIT_WORK_TREE"] = str(work_tree)
        return cls(Path(cwd), MappingProxyType(env))


# ---- reading objects (stateful) ---------------------------------------------

class _CatFile:
    """One persistent ``git cat-file --batch`` (or --batch-check) process."""

    def __init__(self, repo: GitRepo, check: bool):
        self.repo, self.check = repo, check
        self.proc: subprocess.Popen | None = None

    def _start(self) -> subprocess.Popen:
        if self.proc is None or self.proc.poll() is not None:
            mode = "--batch-check" if self.check else "--batch"
            self.proc = subprocess.Popen(["git", "cat-file", mode], cwd=self.repo.cwd,
                                         env=self.repo.env, stdin=subprocess.PIPE,
                                         stdout=subprocess.PIPE)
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
        if self.proc is not None:
            with self.proc:              # closes the pipes (EOF ends git) and waits
                pass
        self.proc = None


class ObjectReader:
    """Reads objects of one repository through persistent ``git cat-file`` processes.

    The processes start on first use. Close the reader when done, or use it
    as a context manager.
    """

    def __init__(self, repo: GitRepo):
        self._blobs = _CatFile(repo, check=False)
        self._ids = _CatFile(repo, check=True)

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

    def close(self) -> None:
        self._blobs.close()
        self._ids.close()

    def __enter__(self) -> "ObjectReader":
        return self

    def __exit__(self, *exc) -> None:
        self.close()


# ---- run_: running git (stateless from here on) -----------------------------


def run(repo: GitRepo, *args: str, input: bytes | None = None, check: bool = True,
        env: dict[str, str] | None = None) -> subprocess.CompletedProcess:
    full_env = dict(repo.env, **(env or {}))
    p = subprocess.run(["git", *args], cwd=repo.cwd, input=input, env=full_env,
                       capture_output=True)
    if check and p.returncode != 0:
        err = p.stderr.decode(errors="replace").strip()
        raise GitError(f"git {args[0]} failed: {err}" if err else f"git {args[0]} failed")
    return p


def run_attached(repo: GitRepo, *args: str) -> int:
    """Run git with the terminal attached (for `csvh git ...`); returns its exit code."""
    return subprocess.run(["git", *args], cwd=repo.cwd, env=repo.env).returncode


def run_text(repo: GitRepo, *args: str, **kw) -> str:
    return run(repo, *args, **kw).stdout.decode()


# ---- git_: thin wrappers of one git command ---------------------------------


def git_add(repo: GitRepo, *paths: str, renormalize: bool = False) -> None:
    run(repo, "add", *(["--renormalize"] if renormalize else []), "--", *paths)


def git_mv(repo: GitRepo, old: str, new: str) -> None:
    run(repo, "mv", "--", old, new)


def git_commit_only(repo: GitRepo, message: str, *paths: str, date: str | None = None) -> str:
    """Commit only the given paths (anything else staged stays staged).

    ``date`` (any form git accepts, e.g. ISO 8601) sets the author and committer
    date; without it git uses the current time.
    """
    env = {"GIT_AUTHOR_DATE": date, "GIT_COMMITTER_DATE": date} if date else None
    run(repo, "commit", "--quiet", "--only", "-m", message, "--", *paths, env=env)
    return rev_head(repo) or ""


def git_config_get(repo: GitRepo, key: str) -> str | None:
    p = run(repo, "config", "--get", key, check=False)
    return p.stdout.decode().strip() if p.returncode == 0 else None


def git_config_set(repo: GitRepo, key: str, value: str) -> None:
    run(repo, "config", "--local", key, value)


def git_var(repo: GitRepo, name: str) -> str:
    return run_text(repo, "var", name).strip()


def git_log(repo: GitRepo, *revs: str, first_parent: bool = True) -> list[LogEntry]:
    """Commits of the revision range, oldest first."""
    args = ["log", "--reverse", "--format=%H%x00%cI%x00%P%x00%s"]
    if first_parent:
        args.append("--first-parent")
    text = run_text(repo, *args, *revs, "--")
    entries = []
    for line in text.splitlines():
        sha, date, parents, subject = line.split("\x00", 3)
        entries.append(LogEntry(sha, date, subject, tuple(parents.split())))
    return entries


def git_merge_file(repo: GitRepo, current: str, base: str, other: str) -> tuple[bytes, int]:
    """Line-based 3-way merge (``git merge-file -p``): (result, number of conflicts)."""
    p = run(repo, "merge-file", "-p", "-L", "ours", "-L", "base", "-L", "theirs",
            current, base, other, check=False)
    if p.returncode > 127:
        err = p.stderr.decode(errors="replace").strip()
        raise GitError(f"git merge-file failed: {err}" if err else "git merge-file failed")
    return p.stdout, p.returncode


# ---- repo_: the repository and its state ------------------------------------


def repo_toplevel(cwd: Path) -> Path | None:
    """Root of the git work tree containing cwd, or None."""
    p = subprocess.run(["git", "rev-parse", "--show-toplevel"], cwd=cwd, env=_clean_env(),
                       capture_output=True)
    return Path(p.stdout.decode().strip()) if p.returncode == 0 else None


def repo_path(repo: GitRepo, name: str) -> Path:
    p = Path(run_text(repo, "rev-parse", "--git-path", name).strip())
    return p if p.is_absolute() else repo.cwd / p


def repo_git_dir(repo: GitRepo) -> Path:
    return Path(run_text(repo, "rev-parse", "--absolute-git-dir").strip())


def repo_clone_local(source: Path, dest: Path, bare: bool = False) -> None:
    """``git clone --local`` of a repository (its git dir or work tree) into dest.

    Without ``bare`` nothing is checked out (``--no-checkout``). Objects are
    hardlinked where the filesystem allows it, else copied.
    """
    args = ["git", "clone", "--quiet", "--local", "--bare" if bare else "--no-checkout",
            str(source), str(dest)]
    p = subprocess.run(args, env=_clean_env(), capture_output=True)
    if p.returncode != 0:       # hardlinks not possible (another filesystem): copy
        shutil.rmtree(dest, ignore_errors=True)
        p = subprocess.run(args[:4] + ["--no-hardlinks"] + args[4:], env=_clean_env(),
                           capture_output=True)
    if p.returncode != 0:
        err = p.stderr.decode(errors="replace").strip()
        raise GitError(f"git clone failed: {err}" if err else "git clone failed")


def repo_busy(repo: GitRepo) -> bool:
    """A merge, cherry-pick, revert or rebase is in progress."""
    return any(repo_path(repo, n).exists() for n in
               ("MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "rebase-merge",
                "rebase-apply"))


def repo_ignores(repo: GitRepo, path: Path) -> bool:
    return run(repo, "check-ignore", "-q", "--", str(path), check=False).returncode == 0


# ---- rev_: revisions to commit ids ------------------------------------------


def rev_resolve(repo: GitRepo, rev: str) -> str:
    """Commit id for a revision; GitError if unknown."""
    p = run(repo, "rev-parse", "--verify", "--quiet", "--end-of-options", f"{rev}^{{commit}}",
            check=False)
    if p.returncode != 0:
        raise GitError(f"unknown revision: {rev}")
    return p.stdout.decode().strip()


def rev_branch(repo: GitRepo) -> str | None:
    """The checked-out branch (short name), None on a detached HEAD."""
    p = run(repo, "symbolic-ref", "--quiet", "--short", "HEAD", check=False)
    return p.stdout.decode().strip() or None


def rev_set_branch(repo: GitRepo, branch: str, commit: str) -> None:
    run(repo, "update-ref", f"refs/heads/{branch}", commit)


def rev_set_ref(repo: GitRepo, ref: str, commit: str) -> None:
    """Point a full ref name (``refs/...``) at a commit."""
    run(repo, "update-ref", ref, commit)


def rev_is_commit(repo: GitRepo, sha: str) -> bool:
    """Whether the repository holds this commit."""
    return run(repo, "cat-file", "-e", f"{sha}^{{commit}}", check=False).returncode == 0


def rev_is_ancestor(repo: GitRepo, ancestor: str, commit: str) -> bool:
    """Whether ``ancestor`` is ``commit`` or one of its ancestors."""
    p = run(repo, "merge-base", "--is-ancestor", ancestor, commit, check=False)
    if p.returncode > 1:
        raise GitError(p.stderr.decode(errors="replace").strip() or "git merge-base failed")
    return p.returncode == 0


def rev_merge_base(repo: GitRepo, a: str, b: str) -> str | None:
    """The best common ancestor of two commits; None if they share no history."""
    p = run(repo, "merge-base", a, b, check=False)
    if p.returncode > 1:
        raise GitError(p.stderr.decode(errors="replace").strip() or "git merge-base failed")
    return p.stdout.decode().strip() or None


def rev_first_parents(repo: GitRepo, rev: str) -> list[str]:
    """The commits on rev's first-parent line, rev first."""
    return run_text(repo, "rev-list", "--first-parent", rev, "--").split()


def rev_head(repo: GitRepo) -> str | None:
    p = run(repo, "rev-parse", "--verify", "--quiet", "HEAD", check=False)
    return p.stdout.decode().strip() or None


def rev_date_epoch(repo: GitRepo, date: str) -> int:
    """A date in any form git understands (``2026-03-10``, ``yesterday``), as Unix time."""
    out = run_text(repo, "rev-parse", f"--before={date}").strip()
    if not out.startswith("--min-age="):
        raise GitError(f"not a date: {date}")
    return int(out.removeprefix("--min-age="))


# ---- index_: the staging area -----------------------------------------------


def index_has(repo: GitRepo, path: str) -> bool:
    return bool(run_text(repo, "ls-files", "--", path).strip())


def index_is_unmerged(repo: GitRepo, path: str) -> bool:
    return bool(run_text(repo, "ls-files", "--unmerged", "--", path).strip())


def index_blob_id(repo: GitRepo, path: str) -> str | None:
    text = run_text(repo, "ls-files", "--stage", "--", path).strip()
    return text.split()[1] if text else None


# ---- hist_: which commits added which files ---------------------------------


def hist_added_paths(repo: GitRepo, revs: list[str], path: str, first_parent: bool = True,
                     diff_filter: str = "A") -> dict[str, list[str]]:
    """Files under ``path`` added by each commit of the range: {commit: [paths]}.

    ``diff_filter`` as in ``git log --diff-filter`` selects other changes, e.g.
    ``MD`` for modified or deleted files.

    Merge commits are left out: git would list what the merged branch added
    under the merge, though the merge didn't add it.
    """
    args = ["log", f"--diff-filter={diff_filter}", "--name-only", "--format=%x00%H",
            "--no-renames", "--no-merges"]
    if first_parent:
        args.append("--first-parent")
    text = run_text(repo, *args, *(revs or ["HEAD"]), "--", path)
    result: dict[str, list[str]] = {}
    for chunk in text.split("\x00")[1:]:
        lines = [ln for ln in chunk.splitlines() if ln.strip()]
        if lines:
            result[lines[0]] = lines[1:]
    return result


def hist_last_touching(repo: GitRepo, rev: str, *paths: str) -> LogEntry | None:
    """The last first-parent commit of rev that changed any of ``paths``."""
    text = run_text(repo, "log", "-1", "--first-parent", "--format=%H%x00%cI%x00%P%x00%s",
                    rev, "--", *paths).strip()
    if not text:
        return None
    sha, date, parents, subject = text.split("\x00", 3)
    return LogEntry(sha, date, subject, tuple(parents.split()))


def hist_changed_paths(repo: GitRepo, commit: str) -> list[str]:
    """Files a commit changed compared with its first parent (all files for a root commit)."""
    out = run_text(repo, "diff-tree", "--no-commit-id", "--name-only", "-r", "--root",
                   "--no-renames", "-m", "--first-parent", commit)
    return [p for p in out.split("\n") if p]


def hist_adding_commit(repo: GitRepo, path: str, rev: str = "HEAD") -> str | None:
    """The commit that added ``path`` (as of rev)."""
    sha = run_text(repo, "log", "--diff-filter=A", "-1", "--format=%H", rev, "--", path).strip()
    return sha or None


# ---- tree_: contents of a commit's tree -------------------------------------


def tree_paths(repo: GitRepo, rev: str, path: str) -> list[str]:
    """Files under ``path`` in the tree of rev."""
    return run_text(repo, "ls-tree", "-r", "--name-only", rev, "--", path).split("\n")[:-1]


# ---- obj_: writing objects without a working tree ---------------------------


@dataclass(frozen=True)
class Ident:
    """An author or committer: name, email and date in git's internal format
    (``<unix time> <+hhmm>``), as git accepts it in ``GIT_AUTHOR_DATE``."""

    name: str
    email: str
    date: str

    def env(self, role: str) -> dict[str, str]:
        return {f"GIT_{role}_NAME": self.name, f"GIT_{role}_EMAIL": self.email,
                f"GIT_{role}_DATE": self.date}


@dataclass(frozen=True)
class CommitInfo:
    commit: str
    tree: str
    parents: tuple[str, ...]
    author: Ident
    committer: Ident
    message: bytes                 # verbatim
    extra_headers: tuple[str, ...]  # e.g. encoding, gpgsig: not carried over by obj_commit


_IDENT = re.compile(r"^(?P<name>.*) <(?P<email>[^>]*)> (?P<date>\d+ [+-]\d{4})$")


def _ident(value: str) -> Ident:
    m = _IDENT.match(value)
    if m is None:
        raise GitError(f"cannot parse identity: {value!r}")
    return Ident(m["name"], m["email"], m["date"])


def obj_commit_read(repo: GitRepo, rev: str) -> CommitInfo:
    """Tree, parents, author, committer and message of a commit."""
    sha = run_text(repo, "rev-parse", "--verify", f"{rev}^{{commit}}").strip()
    raw = run(repo, "cat-file", "commit", sha).stdout
    head, _, message = raw.partition(b"\n\n")
    tree, parents, author, committer, extra = "", [], None, None, []
    for line in head.decode("utf-8", errors="surrogateescape").split("\n"):
        if line.startswith(" "):        # continuation of a multi-line header (gpgsig)
            continue
        name, _, value = line.partition(" ")
        if name == "tree":
            tree = value
        elif name == "parent":
            parents.append(value)
        elif name == "author":
            author = _ident(value)
        elif name == "committer":
            committer = _ident(value)
        else:
            extra.append(name)
    if author is None or committer is None:
        raise GitError(f"commit {sha} has no author or committer")
    return CommitInfo(sha, tree, tuple(parents), author, committer, message, tuple(extra))


def obj_blob_id(repo: GitRepo, data: bytes) -> str:
    """The id bytes would have as a blob, without storing them."""
    return run(repo, "hash-object", "--stdin", input=data).stdout.decode().strip()


def obj_blob_write(repo: GitRepo, data: bytes) -> str:
    """Store bytes as a blob (no filters) and return its id."""
    return run(repo, "hash-object", "-w", "--stdin", input=data).stdout.decode().strip()


def obj_tree_edit(repo: GitRepo, base: str | None, changes: Mapping[str, str | None]) -> str:
    """A new tree: ``base`` (a tree or commit; None for empty) with files replaced.

    ``changes`` maps paths to blob ids, or to None to remove the file. Runs on
    a temporary index, so neither the index nor the working tree is touched.
    """
    with tempfile.TemporaryDirectory(prefix="csvh-index-") as d:
        env = {"GIT_INDEX_FILE": str(Path(d) / "index")}
        if base:
            run(repo, "read-tree", base, env=env)
        else:
            run(repo, "read-tree", "--empty", env=env)
        lines = [f"0 {ZERO}\t{path}" if blob is None else f"100644 {blob}\t{path}"
                 for path, blob in changes.items()]
        if lines:
            run(repo, "update-index", "--index-info", input=("\n".join(lines) + "\n").encode(),
                env=env)
        return run_text(repo, "write-tree", env=env).strip()


def obj_ident(repo: GitRepo, role: str = "AUTHOR") -> Ident:
    """The identity git would use now (``git var GIT_<role>_IDENT``)."""
    return _ident(run_text(repo, "var", f"GIT_{role}_IDENT").strip())


def obj_commit_write(repo: GitRepo, tree: str, parents: tuple[str, ...], message: bytes,
                     author: Ident, committer: Ident) -> str:
    """Create a commit object (no ref moves) and return its id.

    With the same tree, parents, identities and message as an existing commit
    without extra headers, the result is that very commit.
    """
    args = ["commit-tree", tree]
    for p in parents:
        args += ["-p", p]
    env = {**author.env("AUTHOR"), **committer.env("COMMITTER")}
    return run(repo, *args, input=message, env=env).stdout.decode().strip()


# ---- diff_: line diffs ------------------------------------------------------


def diff_hunks(repo: GitRepo, old_blob: str, new_blob: str) -> list[GitHunk]:
    """Line diff of two blobs (``git diff -U0``), without drivers or textconv."""
    text = run(repo, "diff", "-U0", "--no-color", "--no-ext-diff", "--no-textconv",
                    "--no-renames", old_blob, new_blob).stdout.decode()
    return diff_parse_unified(text)


_HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


def diff_parse_unified(text: str) -> list[GitHunk]:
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
