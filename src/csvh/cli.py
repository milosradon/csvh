"""Command line interface."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import CsvhError, __version__, ops
from .diff import diff_tables, format_diff
from .history import compare, format_comparison, format_log
from .store import Repo
from .table import Table


def _split_cols(s: str | None) -> list[str]:
    return [c.strip() for c in s.split(",") if c.strip()] if s else []


# ---- commands ---------------------------------------------------------------

def cmd_init(args) -> None:
    repo = Repo.init(Path(args.table), _split_cols(args.key), _split_cols(args.columns))
    print(f"initialized csvh repository in {repo.git_dir}"
          + (f" (key: {', '.join(repo.key)})" if repo.key else " (no key)"))


def cmd_status(args) -> None:
    repo = Repo.find()
    branch = repo.current_branch() or "(detached)"
    print(f"on branch {branch}")
    head = repo.head()
    if head is None:
        print("no commits yet")
        return
    d = diff_tables(repo.table_at(head), repo.working_table(), repo.key_at(head), repo.key)
    print("clean" if d.empty else f"modified: {d.summary()}")


def _commit(repo: Repo, message: str) -> None:
    sha = repo.commit(repo.working_table(), message)
    print("nothing to commit" if sha is None else f"committed {sha[:10]}")


def cmd_commit(args) -> None:
    _commit(Repo.find(), args.message)


def cmd_log(args) -> None:
    repo = Repo.find()
    if repo.head() is None and args.rev == "HEAD":
        print("no commits yet")
        return
    print(format_log(repo, args.rev))


def _row_op(args, fn) -> None:
    repo = Repo.find()
    table = repo.working_table()
    result = fn(repo, table)
    table.write(repo.table_path)
    print(result)
    if args.message:
        _commit(repo, args.message)


def cmd_insert(args) -> None:
    def fn(repo, t):
        ops.insert(t, repo.key, ops.parse_assignments(args.values))
        return "inserted 1 row"
    _row_op(args, fn)


def cmd_append(args) -> None:
    def fn(repo, t):
        rows = []
        if args.values:
            rows.append(ops.parse_assignments(args.values))
        if args.from_file:
            rows.extend(Table.read(args.from_file).dicts())
        if not rows:
            raise CsvhError("append needs column=value pairs or --from FILE")
        ops.append(t, repo.key, rows)
        return f"appended {len(rows)} row(s)"
    _row_op(args, fn)


def cmd_update(args) -> None:
    def fn(repo, t):
        n = ops.update(t, repo.key, ops.parse_assignments(args.values))
        return f"updated {n} row(s)"
    _row_op(args, fn)


def cmd_upsert(args) -> None:
    def fn(repo, t):
        return ops.upsert(t, repo.key, ops.parse_assignments(args.values)) + " 1 row"
    _row_op(args, fn)


def cmd_delete(args) -> None:
    def fn(repo, t):
        n = ops.delete(t, repo.key, ops.parse_assignments(args.values))
        return f"deleted {n} row(s)"
    _row_op(args, fn)


def cmd_branch(args) -> None:
    repo = Repo.find()
    if args.name:
        repo.create_branch(args.name, args.start)
        print(f"created branch {args.name}")
        return
    current = repo.current_branch()
    for b in repo.branches():
        print(("* " if b == current else "  ") + b)


def cmd_switch(args) -> None:
    repo = Repo.find()
    if args.create:
        repo.create_branch(args.name)
        repo.set_head_branch(args.name)
        print(f"switched to new branch {args.name}")
        return
    repo.require_clean(args.force)
    repo.set_head_branch(args.name)
    repo.checkout_table("HEAD")
    print(f"switched to branch {args.name}")


def cmd_checkout(args) -> None:
    repo = Repo.find()
    repo.require_clean(args.force)
    repo.checkout_table(args.rev)
    print(f"wrote table at {args.rev} to {repo.table_rel}")


def cmd_diff(args) -> None:
    repo = Repo.find()
    revs = args.revs
    if len(revs) > 2:
        raise CsvhError("diff takes at most two revisions")
    rev_a = revs[0] if revs else "HEAD"
    a, key_a = repo.table_at(rev_a), repo.key_at(rev_a)
    if len(revs) == 2:
        b, key_b = repo.table_at(revs[1]), repo.key_at(revs[1])
    else:
        b, key_b = repo.working_table(), repo.key
    d = diff_tables(a, b, key_a, key_b)
    if not d.empty:
        print(format_diff(d))


def cmd_compare(args) -> None:
    repo = Repo.find()
    rev_b, name_b = args.rev_b, args.rev_b
    if args.repo:
        prefix = repo.fetch_other(Path(args.repo))
        try:
            repo.resolve(f"{prefix}/{rev_b}")
            rev_b = f"{prefix}/{rev_b}"
        except CsvhError:
            pass
        name_b = f"{args.repo}:{args.rev_b}"
    print(format_comparison(compare(repo, args.rev_a, rev_b), args.rev_a, name_b))


# ---- parser -----------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="csvh", description="Historized csv tables on top of git.")
    p.add_argument("--version", action="version", version=f"csvh {__version__}")
    sub = p.add_subparsers(dest="command", required=True, metavar="COMMAND")

    s = sub.add_parser("init", help="start tracking a csv table")
    s.add_argument("table")
    s.add_argument("--key", help="comma separated key column(s)")
    s.add_argument("--columns", help="comma separated columns, to create a new table file")
    s.set_defaults(func=cmd_init)

    s = sub.add_parser("status", help="compare the working table with HEAD")
    s.set_defaults(func=cmd_status)

    s = sub.add_parser("commit", help="record the working table")
    s.add_argument("-m", "--message", required=True)
    s.set_defaults(func=cmd_commit)

    s = sub.add_parser("log", help="show history")
    s.add_argument("rev", nargs="?", default="HEAD")
    s.set_defaults(func=cmd_log)

    for name, func, help_ in (("insert", cmd_insert, "add a row (key must be new)"),
                              ("update", cmd_update, "change columns of the row with a key"),
                              ("upsert", cmd_upsert, "update or insert a row"),
                              ("delete", cmd_delete, "delete matching rows")):
        s = sub.add_parser(name, help=help_)
        s.add_argument("values", nargs="+", metavar="COL=VALUE")
        s.add_argument("-m", "--message", help="commit right away with this message")
        s.set_defaults(func=func)

    s = sub.add_parser("append", help="add rows at the end without key check")
    s.add_argument("values", nargs="*", metavar="COL=VALUE")
    s.add_argument("--from", dest="from_file", metavar="FILE", help="csv file with rows to append")
    s.add_argument("-m", "--message", help="commit right away with this message")
    s.set_defaults(func=cmd_append)

    s = sub.add_parser("branch", help="list or create branches")
    s.add_argument("name", nargs="?")
    s.add_argument("start", nargs="?", help="start revision (default HEAD)")
    s.set_defaults(func=cmd_branch)

    s = sub.add_parser("switch", help="switch branch and check out its table")
    s.add_argument("name")
    s.add_argument("-c", "--create", action="store_true", help="create the branch at HEAD")
    s.add_argument("--force", action="store_true", help="discard uncommitted changes")
    s.set_defaults(func=cmd_switch)

    s = sub.add_parser("checkout", help="write the table of a revision to the working file")
    s.add_argument("rev")
    s.add_argument("--force", action="store_true", help="discard uncommitted changes")
    s.set_defaults(func=cmd_checkout)

    s = sub.add_parser("diff", help="diff revisions or a revision and the working table")
    s.add_argument("revs", nargs="*", metavar="REV")
    s.set_defaults(func=cmd_diff)

    s = sub.add_parser("compare", help="compare two histories by content")
    s.add_argument("rev_a")
    s.add_argument("rev_b")
    s.add_argument("--repo", help="path of another csvh repository holding rev_b")
    s.set_defaults(func=cmd_compare)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        args.func(args)
    except CsvhError as e:
        print(f"csvh: error: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
