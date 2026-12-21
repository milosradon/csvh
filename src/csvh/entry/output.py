"""Output: destinations (stdout, pager, -o), formats and colour."""

from __future__ import annotations

import contextlib
import io
import json
import os
import shlex
import shutil
import subprocess
import sys
from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import IO

from .. import gitx
from ..algebra import DELETE, INSERT, Row, RowChange, Schema, rows_diff_to_changeset
from ..csvio import write_csv
from ..domain import DomainError, Repo

COLORS = {"+": "\033[32m", "-": "\033[31m", "~": "\033[33m"}
RESET = "\033[0m"


def warn(msg: str) -> None:
    print(f"warning: {msg}", file=sys.stderr)


def warn_if_unignored(repo: Repo | None, path: Path) -> None:
    """Warn about user files inside the work tree that git could pick up."""
    if repo is None:
        return
    try:
        rel = path.resolve().relative_to(repo.root).as_posix()
    except ValueError:
        return                                        # outside the work tree
    if (repo.registry().by_path(rel) or gitx.repo_ignores(repo.git, path)
            or gitx.index_has(repo.git, rel)):
        return
    warn(f"{rel} is inside the work tree and not ignored; it may get committed")


def output_path(repo: Repo | None, name: str) -> Path:
    """``-o NAME``: a bare name goes to .csvh/out/, a path is used as given."""
    if "/" not in name and repo is not None:
        out = repo.csvh_dir / "out"
        out.mkdir(parents=True, exist_ok=True)
        return out / name
    return Path(name)


def input_path(repo: Repo | None, name: str) -> Path:
    """``--file NAME``: as given, else a relative NAME is looked up in .csvh/inbox/.

    ``supplier/x.csv`` finds ``.csvh/inbox/supplier/x.csv``; nothing outside
    the inbox is found that way.
    """
    p = Path(name)
    if p.exists():
        warn_if_unignored(repo, p)
        return p
    if repo is not None and not p.is_absolute():
        q = repo.inbox / p
        if q.is_file() and repo.inbox_rel(q) is not None:
            return q
    raise DomainError(f"no such file: {name}"
                      + (" (also not in .csvh/inbox/)" if not p.is_absolute() else ""))


class Sink:
    """Where a command writes: a file, the pager or stdout."""

    def __init__(self, stream: IO[str], tty: bool, color: bool):
        self.stream, self.tty, self.color = stream, tty, color

    @property
    def width(self) -> int | None:
        """The terminal's width in characters; None when not writing to a terminal."""
        return shutil.get_terminal_size().columns if self.tty else None

    def line(self, text: str = "") -> None:
        self.stream.write(text + "\n")

    def paint(self, mark: str, text: str) -> str:
        return f"{COLORS[mark]}{text}{RESET}" if self.color and mark in COLORS else text


@contextlib.contextmanager
def open_sink(repo: Repo | None, out: str | None, pager: bool, color: str) -> Iterator[Sink]:
    if out:
        path = output_path(repo, out)
        warn_if_unignored(repo, path)
        with open(path, "w", encoding="utf-8", newline="") as f:
            yield Sink(f, False, color == "always")
        return
    tty = sys.stdout.isatty()
    use_color = color == "always" or (color == "auto" and tty)
    cmd = _pager_command(repo) if (pager and tty) else None
    if not cmd:
        yield Sink(sys.stdout, tty, use_color)
        return
    env = dict(os.environ)
    env.setdefault("LESS", "FRX")
    env.setdefault("LV", "-c")
    proc = subprocess.Popen(cmd, shell=True, stdin=subprocess.PIPE, env=env)
    assert proc.stdin
    stdin = io.TextIOWrapper(proc.stdin, encoding="utf-8", newline="")
    try:
        yield Sink(stdin, True, use_color)
    except BrokenPipeError:
        pass
    finally:
        with contextlib.suppress(BrokenPipeError):
            stdin.close()
        proc.wait()


def _pager_command(repo: Repo | None) -> str | None:
    try:
        cmd = gitx.git_var(repo.git, "GIT_PAGER") if repo else os.environ.get("PAGER", "less")
    except Exception:
        cmd = "less"
    return None if cmd in ("", "cat") else resolve_pager(cmd)


def resolve_pager(cmd: str, which=shutil.which, windows: bool = os.name == "nt") -> str | None:
    """The pager command, if its program can be found; else None (print to stdout).

    Git's default pager is ``less``. Git for Windows ships it in its own
    ``usr/bin``, which isn't on PATH for cmd or PowerShell; it is used from there.
    """
    try:
        parts = shlex.split(cmd, posix=not windows)
    except ValueError:
        return cmd                       # let the shell make sense of it
    if not parts:
        return None
    prog, rest = parts[0].strip('"'), cmd.lstrip()[len(parts[0]):]
    if which(prog):
        return cmd
    if windows:
        bundled = _git_for_windows_tool(prog, which)
        if bundled is not None:
            return subprocess.list2cmdline([str(bundled)]) + rest
    return None


def _git_for_windows_tool(prog: str, which) -> Path | None:
    """``<Git install>/usr/bin/<prog>.exe``, found from git.exe (in cmd/, bin/ or mingw64/bin/)."""
    git = which("git")
    if not git:
        return None
    name = prog if prog.lower().endswith(".exe") else prog + ".exe"
    for d in list(Path(git).resolve().parents)[:3]:
        tool = d / "usr" / "bin" / name
        if tool.is_file():
            return tool
    return None


# ---- formats ----------------------------------------------------------------------

def table_columns(widths: list[int], keep: list[bool], cols: int | str | None,
                  width: int | None) -> list[int]:
    """Indexes of the columns the table format shows (docs/plan.md, 12).

    ``cols``: a count, "fit" (as many as ``width`` allows; all without a width) or None
    (all). The ``keep`` columns are always shown; the others are taken from the left.
    """
    if cols is None or (cols == "fit" and width is None):
        return list(range(len(widths)))
    chosen = {i for i, k in enumerate(keep) if k}
    used = sum(widths[i] for i in chosen) + 2 * max(0, len(chosen) - 1)
    for i in range(len(widths)):
        if i in chosen:
            continue
        if cols == "fit":
            extra = widths[i] + (2 if chosen else 0)
            if used + extra > width:
                break
            used += extra
        elif len(chosen) >= cols:
            break
        chosen.add(i)
    return sorted(chosen)


def write_rows(sink: Sink, header: tuple[str, ...], rows: Iterable[Row], fmt: str,
               cols: int | str | None = None, keep: Iterable[str] = (),
               marks: list[str] | None = None) -> None:
    """Rows in ``fmt``. In the table format, ``cols`` and ``keep`` choose the columns
    (see table_columns), and ``marks`` (one per row) colours each row; csv and json
    always have every column."""
    if fmt == "csv":
        write_csv(sink.stream, header, rows)
    elif fmt == "json":
        sink.stream.write("[")
        for i, r in enumerate(rows):
            sink.stream.write(("," if i else "") + "\n  " +
                              json.dumps(dict(zip(header, r)), ensure_ascii=False))
        sink.stream.write("\n]\n")
    else:                                        # table / text: aligned columns
        rows = list(rows)
        widths = [max([len(h)] + [len(r[i]) for r in rows]) for i, h in enumerate(header)]
        keep = set(keep)
        shown = table_columns(widths, [h in keep for h in header], cols, sink.width)

        def line(values) -> str:
            return "  ".join(values[i].ljust(widths[i]) for i in shown).rstrip()
        sink.line(line(header))
        sink.line("  ".join("-" * widths[i] for i in shown))
        for n, r in enumerate(rows):
            sink.line(sink.paint(marks[n], line(r)) if marks else line(r))
        left = len(header) - len(shown)
        if left:
            sink.line(f"\u2026 {left} column{'s' if left > 1 else ''} not shown "
                      f"(--cols all shows them)")


def _q(v: str) -> str:
    return repr(v) if (v == "" or v != v.strip() or "," in v or "'" in v) else v


def change_text(schema: Schema, c: RowChange) -> tuple[str, str]:
    """(mark, text) for one change."""
    if c.op == INSERT or c.op == DELETE:
        row = c.new if c.op == INSERT else c.old
        mark = "+" if c.op == INSERT else "-"
        if not schema.keyed:
            return mark, ", ".join(f"{k}={_q(v)}" for k, v in zip(schema.columns, row))
        rest = [(k, v) for k, v in zip(schema.columns, row) if k not in schema.key]
        return mark, (schema.key_desc(c.key) + "  " +
                      ", ".join(f"{k}={_q(v)}" for k, v in rest)).rstrip()
    cells = "; ".join(f"{k}: {_q(o)} -> {_q(n)}" for k, o, n in c.cells(schema))
    return "~", f"{schema.key_desc(c.key)}  {cells}"


MARKS = {INSERT: "+", DELETE: "-"}


def difference_rows(schema: Schema, changes: Iterable[RowChange]
                    ) -> tuple[list[Row], list[str], list[str]]:
    """A table of differences (docs/plan.md, 5a): (rows of ``_op`` + the table's
    columns, the mark of each row, the columns some update changed).

    Inserts show their new row, deletes their old one; updates show the key and
    ``old -> new`` in the changed cells, and leave the other cells empty.
    """
    rows, marks, changed = [], [], {}
    index = {k: i for i, k in enumerate(schema.columns)}
    for c in changes:
        if c.op in MARKS:
            row = list(c.new if c.op == INSERT else c.old)
        else:
            row = [v if k in schema.key else "" for k, v in zip(schema.columns, c.new)]
            for k, o, n in c.cells(schema):
                row[index[k]] = f"{_q(o)} -> {_q(n)}"
                changed[k] = None
        rows.append((c.op, *row))
        marks.append(MARKS.get(c.op, "~"))
    return rows, marks, [k for k in schema.columns if k in changed]


def change_json(schema: Schema, c: RowChange) -> dict:
    d = {"op": c.op, "key": dict(zip(schema.key, c.key)),
         "old": dict(zip(schema.columns, c.old)) if c.old else None,
         "new": dict(zip(schema.columns, c.new)) if c.new else None}
    if c.old and c.new:
        d["cells"] = [{"column": k, "old": o, "new": n} for k, o, n in c.cells(schema)]
    return d


def write_changes(sink: Sink, schema: Schema, changes: list[RowChange], fmt: str,
                  indent: str = "") -> None:
    if fmt == "csv":
        header, rows = rows_diff_to_changeset(schema, changes)
        write_csv(sink.stream, header, rows)
    elif fmt == "json":
        json.dump([change_json(schema, c) for c in changes], sink.stream, indent=2,
                  ensure_ascii=False)
        sink.line()
    else:
        for c in changes:
            mark, text = change_text(schema, c)
            sink.line(indent + sink.paint(mark, f"{mark} {text}"))
