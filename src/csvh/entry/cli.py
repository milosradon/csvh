"""The csvh command line, and the entry points git calls (filter, diff driver, hooks)."""

from __future__ import annotations

import argparse
import contextlib
import json
import subprocess
import sys
from pathlib import Path

from .. import CsvhError, __version__, gitx
from ..algebra import OVERRIDE_COLUMNS, Summary, date_format, date_utc, rows_diff_summarize
from ..csvio import UTF8, normalize_encoding
from ..domain import (INSTALL_LEVEL, ConstantViolation, DomainError, EditionError, Registry,
                      Repo, clean, describe_editions, diff_files, merge_files,
                      merge_registries, require_install_level, write_conflicts)
from ..gitx import GitError
from .. import workflows as wf
from .output import (Sink, change_json, change_text, difference_rows, input_path,
                     open_sink, warn, warn_if_unignored, write_changes, write_rows)

EXIT_OK, EXIT_ERROR, EXIT_USAGE, EXIT_GIT, EXIT_CONSTANT, EXIT_EDITION = 0, 1, 2, 3, 4, 5
INTERNAL = {"filter-clean", "diff-driver", "merge-driver", "merge-registry", "hook"}
NO_REPO_NEEDED = INTERNAL | {"install", "init", "git"}


def install_command() -> list[str]:
    return [sys.executable, "-m", "csvh"]


# Repositories opened while a command runs; main() closes them when it returns.
_open_repos = contextlib.ExitStack()


def _repo() -> Repo:
    return _open_repos.enter_context(Repo.find())


DEFAULT_HEAD = 27   # entries of log and trace in the text format (docs/plan.md, 5a)


def _count(text: str, words: tuple[str, ...]) -> int | str | None:
    """A count, or one of ``words``; None if it is neither."""
    if text in words:
        return text
    try:
        n = int(text)
    except ValueError:
        return None
    return n if n >= 0 else None


def _count_arg(*words: str):
    """An argparse type: a count or one of ``words``."""
    def parse(text: str) -> int | str:
        v = _count(text, words)
        if v is None:
            raise argparse.ArgumentTypeError(
                f"not a count or {' or '.join(repr(w) for w in words)}: {text!r}")
        return v
    return parse


def _setting(repo: Repo, key: str, *words: str) -> int | str | None:
    """A preference from git config (docs/plan.md, 12): a count or one of ``words``."""
    text = gitx.git_config_get(repo.git, key)
    if text is None:
        return None
    v = _count(text, words)
    if v is None:
        raise DomainError(f"git config {key} is not a count or "
                          f"{' or '.join(repr(w) for w in words)}: {text!r}")
    return v


def _sink(args, repo: Repo | None, pager: bool = True):
    return open_sink(repo, getattr(args, "output", None), pager and not args.no_pager,
                     args.color)


def _summary_json(s: Summary) -> dict:
    return {"inserted": s.inserted, "deleted": s.deleted, "updated": s.updated}


def _short_date(iso: str) -> str:
    return iso[:16].replace("T", " ")


# ---- setup & tables -----------------------------------------------------------------

def cmd_init(args) -> int:
    repo, msgs = wf.init(Path(args.dir), install_command())
    _open_repos.enter_context(repo)
    for m in msgs:
        print(m)
    return EXIT_OK


def cmd_git(args) -> int:
    """Run git on the repository csvh uses (needed in standalone mode)."""
    return gitx.run_attached(_repo().git, *args.args)


def cmd_install(args) -> int:
    for m in wf.install(_repo(), install_command()):
        print(m)
    return EXIT_OK


def cmd_create(args) -> int:
    keys = [k.strip() for k in (args.key or "").split(",") if k.strip()]
    columns = args.columns.split(",") if args.columns is not None else None
    _, msgs = wf.create_table(_repo(), Path(args.file), keys, columns,
                              Path(args.like) if args.like else None, args.encoding,
                              args.name, args.message, install_command(),
                              keep_originals=args.keep_originals)
    for m in msgs:
        if m.startswith("warning: "):
            warn(m.removeprefix("warning: "))
        else:
            print(m)
    return EXIT_OK


def cmd_rm(args) -> int:
    spec = wf.remove_table(_repo(), args.table, args.message)
    print(f"removed table {spec.name}; {spec.path} stays in git as a plain file")
    return EXIT_OK


def cmd_mv(args) -> int:
    spec = wf.move_table(_repo(), args.table, Path(args.new_path), args.message)
    print(f"moved table {spec.name} to {spec.path}")
    return EXIT_OK


def cmd_tables(args) -> int:
    repo = _repo()
    tables = wf.list_tables(repo)
    with _sink(args, repo, pager=False) as sink:
        if args.format == "json":
            json.dump({"edition": repo.registry().edition,
                       "tables": {t.name: t.to_json() for t in tables}}, sink.stream, indent=2)
            sink.line()
        else:
            for t in tables:
                sink.line(f"{t.name}\t{t.path}\tkey: {', '.join(t.key) or '-'}\t"
                          f"storage: {t.storage}")
    return EXIT_OK


# ---- working file & views -------------------------------------------------------------

# ---- deliveries ---------------------------------------------------------------------

DELIVERY_HELP = {
    "apply": "apply a change set (optional _op column: insert, update, upsert, delete)",
    "insert": "insert the rows of a file (fails if a key exists)",
    "append": "alias of insert",
    "update": "update rows (fails if a key is missing; only the file's columns change)",
    "upsert": "insert or update the rows of a file",
    "delete": "delete the rows whose keys are in a file",
    "snapshot": "replace the whole table with a file (rows not in it are deleted)",
}


def cmd_deliver(args) -> int:
    repo = _repo()
    command = "insert" if args.command == "append" else args.command
    if getattr(args, "from_rev", None) is not None:
        data, filename, inbox = b"", "", None
    elif args.file is None:
        raise CsvhError("give --file" + (" or --from" if command == "snapshot" else ""))
    elif args.file == "-":
        data, filename, inbox = sys.stdin.buffer.read(), "stdin", None
    else:
        path = input_path(repo, args.file)
        data, filename = path.read_bytes(), args.file
        inbox = path if repo.inbox_rel(path) is not None else None
    want = args.dry and not args.summary
    p, commit = wf.deliver(repo, args.table, command, data, filename, label=args.label,
                           message=args.message, dry=args.dry, want_changes=want,
                           inbox_file=inbox, encoding=args.encoding, date=args.date,
                           from_rev=getattr(args, "from_rev", None))
    for w in p.warnings:
        warn(w)
    if args.dry:
        with _sink(args, repo) as sink:
            if want:
                write_changes(sink, p.spec.schema, p.changes, "text")
            sink.line(f"{p.summary}  (dry run: nothing written)")
        return EXIT_OK
    print(f"delivered {p.record.name} to {p.spec.name}: {p.summary} (commit {commit[:10]})")
    return EXIT_OK


def _require_dry(args) -> None:
    if args.overrides and not args.dry:
        raise CsvhError("--overrides needs --dry")


def _print_overrides(args, repo: Repo, steps) -> int:
    """``--dry --overrides``: every override of the replayed entries, as csv."""
    rows = []
    for s in steps:
        spec = repo.registry_at("HEAD").tables.get(s.table)
        for o in s.override_rows:
            key = spec.schema.key_desc(o.key) if spec and spec.schema.keyed else ";".join(o.key)
            rows.append((s.table, key, s.source, o.kind, o.column, o.before, o.rewritten,
                         o.replayed))
    with _sink(args, repo, pager=False) as sink:
        write_rows(sink, OVERRIDE_COLUMNS, rows, "csv")
    return EXIT_OK


def cmd_backfill(args) -> int:
    _require_dry(args)
    repo = _repo()
    manifest = input_path(repo, args.manifest)
    items, rebuilt = wf.backfill(repo, manifest, args.table, dry=args.dry,
                                 encoding=args.encoding, source=args.manifest,
                                 clone=Path(args.clone) if args.clone else None,
                                 install_command=install_command(), detail=args.overrides)
    if args.overrides:
        return _print_overrides(args, repo, rebuilt.steps if rebuilt else [])
    counts = {"new": 0, "past": 0, "applied": 0, "delivered": 0}
    for i in items:
        warn_if_unignored(repo, i.entry.path)
        for w in i.warnings:
            warn(w)
        counts[i.status] += 1
        head = f"{date_format(i.entry.when)}  {i.spec.name}  {i.entry.file}"
        if i.status == "applied":
            print(f"{head}  already applied ({i.name})")
        elif rebuilt is None:
            commit = f" (commit {i.commit[:10]})" if i.commit else ""
            print(f"{head}  {i.summary}  {i.name}{commit}")
    if rebuilt is not None:
        _print_rebuilt(rebuilt, args.clone, args.dry)
        n = counts["new"] + counts["past"]
        print(f"{n} {'to deliver' if args.dry else 'delivered'} into the clone, "
              f"{counts['applied']} already applied")
    elif args.dry:
        print(f"{counts['new']} to deliver, {counts['applied']} already applied "
              f"(dry run: nothing written)")
    else:
        print(f"{counts['delivered']} delivered, {counts['applied']} already applied")
    return EXIT_OK


def cmd_commit(args) -> int:
    repo = _repo()
    want = args.dry and not args.summary
    group = args.command == "group-commit"
    done = wf.commit_edits(repo, args.table, getattr(args, "all", False), label=args.label,
                           message=args.message, dry=args.dry, want_changes=want,
                           date=args.date, group=group)
    if args.dry:
        with _sink(args, repo) as sink:
            for p, _ in done:
                sink.line(f"{p.spec.name}:")
                if want:
                    write_changes(sink, p.spec.schema, p.changes, "text")
                sink.line(f"patch {p.spec.name}: {p.summary}  (dry run: nothing written)")
        return EXIT_OK
    for p, commit in done:
        print(f"delivered {p.record.name} to {p.spec.name} as a patch: {p.summary} "
              f"(commit {commit[:10]})")                                # type: ignore[index]
    if group and len(done) > 1:
        print(f"one group commit for {len(done)} tables")
    return EXIT_OK


def cmd_delivery_show(args) -> int:
    repo = _repo()
    spec, header, rows = wf.delivery_show(repo, args.id)
    with _sink(args, repo) as sink:
        _table_rows(args, repo, sink, header, rows, _keep(spec, header))
    return EXIT_OK


def cmd_status(args) -> int:
    repo = _repo()
    branch = gitx.run(repo.git, "symbolic-ref", "--short", "-q", "HEAD", check=False).stdout
    mode = " (standalone repository in .csvh/git)" if repo.standalone else ""
    print(f"on branch {branch.decode().strip() or '(detached)'}{mode}, "
          f"edition {repo.registry().edition}")
    items = wf.status(repo)
    if not items:
        print("no tables yet; create one with 'csvh create <file> --key ... --columns ...'")
    for s in items:
        line = f"{s.spec.name} ({s.spec.path}): {s.state}"
        if s.state == "modified":
            line += f" {s.summary}"
        if s.detail:
            line += f": {s.detail}"
        if s.conflicts == "pending":
            line += "  [unresolved conflicts; run 'csvh resolve']"
        elif s.conflicts == "stale":
            line += "  [leftover conflict file of an aborted merge; 'csvh resolve' removes it]"
        print(line)
    return EXIT_OK


def cmd_show(args) -> int:
    repo = _repo()
    spec, _, rows = wf.show(repo, args.table, args.rev, args.at)
    with _sink(args, repo) as sink:
        _table_rows(args, repo, sink, spec.columns, rows, spec.key)
    return EXIT_OK


def _head(args, repo: Repo) -> int | None:
    """The --head limit (None: no limit): given, else in the text format git config
    csvh.head or 27 (docs/plan.md, 5a)."""
    head = args.head
    if head is None:
        if args.format not in ("text", "table"):
            return None
        head = _setting(repo, "csvh.head", "all")
    if head is None:
        return DEFAULT_HEAD
    return None if head == "all" else head


def _cols(args, repo: Repo) -> int | str | None:
    """The --cols choice for the table format (None: all): given, else git config
    csvh.cols, else 'fit' (docs/plan.md, 12)."""
    cols = args.cols if args.cols is not None else _setting(repo, "csvh.cols", "fit", "all")
    if cols is None:
        return "fit"
    return None if cols == "all" else cols


def _table_rows(args, repo: Repo, sink, header, rows, keep=(), marks=None) -> None:
    """write_rows, with --cols for the table format."""
    cols = _cols(args, repo) if args.format == "table" else None
    write_rows(sink, header, rows, args.format, cols, keep, marks)


def _difference_table(args, repo: Repo, sink, spec, changes, front=()) -> None:
    """A table of differences (docs/plan.md, 5a). ``front``: (header, one tuple of
    values per change) of the columns before ``_op``."""
    rows, marks, changed = difference_rows(spec.schema, changes)
    if front:
        header, values = front
        rows = [v + r for v, r in zip(values, rows)]
    else:
        header = ()
    header = (*header, "_op", *spec.columns)
    keep = [*header[:header.index("_op") + 1], *spec.key, *changed]
    _table_rows(args, repo, sink, header, rows, keep, marks)


def _newest_first(events: list) -> list:
    """Trace events (oldest first) newest first; the changes of one commit keep
    their key order (docs/plan.md, 5a)."""
    groups: list[list] = []
    for e in events:
        if groups and groups[-1][0][0].commit == e[0].commit:
            groups[-1].append(e)
        else:
            groups.append([e])
    return [e for g in reversed(groups) for e in g]


def _omitted(sink, n: int, what: str) -> None:
    if n:
        sink.line(f"\u2026 {n} older {what} not shown (--head all shows them)")


def _keep(spec, header) -> list[str]:
    """The columns the table format always shows: the key and those csvh adds."""
    return [*spec.key, *(h for h in header if h not in spec.columns)]


def cmd_log(args) -> int:
    repo = _repo()
    spec, items, omitted = wf.log(repo, args.table, args.revs, with_changes=args.changes,
                                  head=_head(args, repo))
    if args.order == "asc":
        items = items[::-1]
    with _sink(args, repo) as sink:
        if args.format == "json":
            json.dump([{"commit": i.state.commit, "date": i.state.date,
                        "subject": i.state.subject, "kind": i.kind,
                        "delivery": i.state.delivery or None,
                        **({"from": i.source[1]} if i.source else {}),
                        **({"group": i.group} if i.group else {}),
                        "summary": _summary_json(i.summary) if i.summary else None,
                        "error": i.error or None,
                        **({"changes": [change_json(spec.schema, c) for c in i.changes]}
                           if i.changes is not None else {})}
                       for i in items], sink.stream, indent=2, ensure_ascii=False)
            sink.line()
            return EXIT_OK
        for i in items:
            kind = f"delivery {i.state.delivery}" if i.state.delivery else i.kind
            if i.source:
                kind += f", from {i.source[0]}@{i.source[1][:10]}"
            if i.group:
                kind += f", group: {', '.join(i.group)}"
            counts = str(i.summary) if i.summary else "?"
            sink.line(f"{sink.paint('~', i.state.commit[:10])}  {_short_date(i.state.date)}"
                      f"  {counts:<16} {i.state.subject}  ({kind})")
            if i.error:
                sink.line(f"    {i.error}")
            if i.changes:
                write_changes(sink, spec.schema, i.changes, "text", indent="    ")
        _omitted(sink, omitted, "commit" if omitted == 1 else "commits")
    return EXIT_OK


def cmd_diff(args) -> int:
    repo = _repo()
    spec, changes = wf.diff_view(repo, args.table, args.revs)
    with _sink(args, repo) as sink:
        if args.summary:
            s = rows_diff_summarize(changes)
            if args.format == "json":
                json.dump(_summary_json(s), sink.stream)
                sink.line()
            else:
                sink.line(str(s))
        elif args.format == "table":
            _difference_table(args, repo, sink, spec, changes)
        else:
            write_changes(sink, spec.schema, changes, args.format)
    return EXIT_OK


def cmd_trace(args) -> int:
    repo = _repo()
    keys_file = None
    if args.file == "-":
        keys_file = (sys.stdin.buffer.read(), "stdin")
    elif args.file:
        path = input_path(repo, args.file)
        keys_file = (path.read_bytes(), args.file)
    spec, events, warnings = wf.trace_view(repo, args.table, args.revs, keys_file=keys_file,
                                           key_values=args.key, encoding=args.encoding)
    for w in warnings:
        warn(w)
    head = _head(args, repo)
    omitted = max(0, len(events) - head) if head is not None else 0
    events = events[omitted:]
    if args.order == "desc":
        events = _newest_first(events)
    with _sink(args, repo) as sink:
        if args.format in ("csv", "json"):
            header = ("_commit", "_date", "_delivery", "_op") + spec.columns
            rows = [(s.commit, s.date, s.delivery, c.op) + (c.new or c.old)
                    for s, c in events]
            write_rows(sink, header, rows, args.format)
            return EXIT_OK
        if args.format == "table":
            front = [(s.commit[:10], _short_date(s.date), s.delivery) for s, _ in events]
            _difference_table(args, repo, sink, spec, [c for _, c in events],
                              (("_commit", "_date", "_delivery"), front))
            _omitted(sink, omitted, "change" if omitted == 1 else "changes")
            return EXIT_OK
        for s, c in events:
            mark, text = change_text(spec.schema, c)
            via = f"  (delivery {s.delivery})" if s.delivery else ""
            sink.line(f"{s.commit[:10]}  {_short_date(s.date)}  "
                      f"{sink.paint(mark, f'{mark} {text}')}{via}")
        _omitted(sink, omitted, "change" if omitted == 1 else "changes")
    return EXIT_OK


def cmd_timeline(args) -> int:
    repo = _repo()
    spec, header, rows = wf.timeline_view(repo, args.table, args.revs)
    with _sink(args, repo) as sink:
        _table_rows(args, repo, sink, header, rows, _keep(spec, header))
    return EXIT_OK


def cmd_history_export(args) -> int:
    repo = _repo()
    header, rows = wf.history_export(repo, args.table)
    with _sink(args, repo) as sink:
        _table_rows(args, repo, sink, header, rows)
    return EXIT_OK


def cmd_history_rebuild(args) -> int:
    _require_dry(args)
    repo = _repo()
    plan = input_path(repo, args.plan)
    r = wf.history_rebuild(repo, plan, Path(args.clone) if args.clone else None, dry=args.dry,
                           encoding=args.encoding, source=args.plan,
                           install_command=install_command(), detail=args.overrides)
    if args.overrides:
        return _print_overrides(args, repo, r.steps)
    _print_rebuilt(r, args.clone, args.dry)
    return EXIT_OK


def cmd_history_rebuilds(args) -> int:
    repo = _repo()
    records = wf.history_rebuilds(repo)
    with _sink(args, repo, pager=False) as sink:
        if args.format == "json":
            json.dump([{"name": r.name, "commit": r.commit, **r.data} for r in records],
                      sink.stream, indent=2, ensure_ascii=False)
            sink.line()
            return EXIT_OK
        if not records:
            sink.line("no rebuild records on this branch")
        for r in records:
            d = r.data
            base = (d.get("base") or "none")[:10]
            sink.line(f"{d.get('rebuilt_at', '?')}  {d.get('command', '?')}  old tip "
                      f"{d.get('old_tip', '?')[:10]}  base {base}  {r.rewritten} commit(s) "
                      f"rewritten  ({r.name})")
            for e in d.get("entries", []):
                was = f"  (was {e['was']})" if e.get("was") else ""
                sink.line(f"    {e.get('date', '')}  {e.get('table', '')}  "
                          f"{e.get('source', '')}  {e.get('action', '')}{was}")
    return EXIT_OK


def _print_step(s, dry: bool) -> None:
    counts = f"  {s.summary}" if s.summary is not None else ""
    commit = f"  (commit {s.commit[:10]})" if s.commit and not dry else ""
    print(f"{s.date}  {s.table}  {s.source}  {s.action}{counts}{commit}")
    if s.overrides:
        print(f"    overrides {s.source}: {s.overrides}")


def _print_rebuilt(r, clone: str | None, dry: bool) -> None:
    for s in r.steps:
        _print_step(s, dry)
    if r.start is None and not r.steps:
        what = "the plan matches the history: nothing to rebuild"
    elif r.start is None:
        what = "new commits appended at the tip"
    else:
        what = f"rebuilt from {r.start[:10]} on: {r.rewritten} commit(s) rewritten"
    record = f" (rebuild record {r.record})" if r.record else ""
    print(f"{what} (dry run: nothing written)" if dry
          else f"{what}; the result is in {clone}{record}")


def cmd_compare(args) -> int:
    repo = _repo()
    spec, c = wf.compare_view(repo, args.table, args.rev_a, args.rev_b)
    a, b = args.rev_a, args.rev_b
    with _sink(args, repo, pager=False) as sink:
        if args.format == "json":
            def st(s):
                return {"commit": s.commit, "date": s.date, "subject": s.subject,
                        "content": s.content}
            json.dump({"a": a, "b": b, "states_a": len(c.a), "states_b": len(c.b),
                       "common": c.common, "identical": c.identical,
                       "final_equal": c.final_equal,
                       "common_last": st(c.a[c.common - 1]) if c.common else None,
                       "shared_later": [[st(x), st(y)] for x, y in c.shared_later]},
                      sink.stream, indent=2)
            sink.line()
            return EXIT_OK
        sink.line(f"{spec.name}: {a} has {len(c.a)} state(s), {b} has {len(c.b)}")
        if c.identical:
            sink.line("the histories are identical in content")
            return EXIT_OK
        if c.common:
            la, lb = c.a[c.common - 1], c.b[c.common - 1]
            same = "" if la.commit == lb.commit else " (same content, different commits)"
            sink.line(f"common history: {c.common} state(s), last: "
                      f"{la.commit[:10]} {la.subject}{same}")
        else:
            sink.line("no common initial state")
        sink.line(f"diverged: {len(c.a) - c.common} later state(s) in {a}, "
                  f"{len(c.b) - c.common} in {b}")
        if c.shared_later:
            sink.line("same content reached on both sides after diverging:")
            for x, y in c.shared_later:
                sink.line(f"  {a} {x.commit[:10]} {x.subject}  ==  {b} {y.commit[:10]} {y.subject}")
        if c.final_equal:
            sink.line("the final states are identical")
    return EXIT_OK


def cmd_check(args) -> int:
    found = wf.check(_repo(), args.revs)
    for p in found:
        print(p, file=sys.stderr)
    problems = [p for p in found if not p.warning]
    if not problems:
        print("ok")                    # warnings went to stderr; stdout stays "ok"
        return EXIT_OK
    return EXIT_CONSTANT if any(p.constant for p in problems) else EXIT_ERROR


# ---- called by git ----------------------------------------------------------------

def cmd_filter_clean(args) -> int:
    data = sys.stdin.buffer.read()
    try:
        out, warning = clean(_repo(), args.path, data)
    except CsvhError as e:
        out, warning = data, f"csvh: {e}"
    if warning:
        print(warning, file=sys.stderr)
    sys.stdout.buffer.write(out)
    return EXIT_OK                     # never fail: git status must keep working


def cmd_diff_driver(args) -> int:
    a = args.args
    if len(a) != 7:
        print(f"csvh: {a[0] if a else '?'}: unmerged")
        return EXIT_OK
    path, old_file, _, _, new_file, _, _ = a

    def read(p: str) -> bytes:
        return b"" if p == "/dev/null" else Path(p).read_bytes()

    try:
        repo = _repo()
        result = diff_files(repo, path, read(old_file), read(new_file))
    except CsvhError as e:
        print(f"csvh diff {path}: cannot compare as a table: {e}")
        result = None
    if result is None:
        sys.stdout.flush()
        subprocess.run(["git", "diff", "--no-index", "--no-ext-diff", "--", old_file, new_file])
        return EXIT_OK
    spec, changes = result
    print(f"csvh diff {path}  ({spec.name}: {rows_diff_summarize(changes)})")
    write_changes(Sink(sys.stdout, False, False), spec.schema, changes, "text")
    return EXIT_OK


def cmd_merge_driver(args) -> int:
    """git merge driver: %O %A %B %P. Writes the result into %A; non-zero = conflicts."""
    base, ours, theirs = (Path(p).resolve() for p in (args.base, args.ours, args.theirs))
    try:
        repo = _repo()
        r = merge_files(repo, args.path, base, ours, theirs)
    except CsvhError as e:
        print(f"csvh: cannot merge {args.path}: {e}", file=sys.stderr)
        return EXIT_ERROR                       # %A stays "ours"; git marks a conflict
    ours.write_bytes(r.data)
    if r.error:
        print(f"csvh: {args.path}: merged as text ({r.error})", file=sys.stderr)
    if r.spec is None or r.how == "text":
        return EXIT_ERROR if r.text_conflicts else EXIT_OK
    if r.conflicts:
        cf = write_conflicts(repo, r.spec, r.conflicts)
        print(f"csvh: {r.spec.name}: {len(r.conflicts)} conflict(s) merging {args.path}; "
              f"decide them in column _resolved of {repo.rel(cf)}, "
              f"then run 'csvh resolve -t {r.spec.name}' (or --ours/--theirs)",
              file=sys.stderr)
        return EXIT_ERROR
    repo.conflict_file(r.spec.name).unlink(missing_ok=True)      # leftover of an earlier merge
    if r.how == "keys":
        print(f"csvh: {r.spec.name}: merged {args.path} by key", file=sys.stderr)
    return EXIT_OK


def cmd_merge_registry(args) -> int:
    """git merge driver for .csvh/tables.json: %O %A %B %P. Non-zero = conflict."""
    ours = Path(args.ours)
    try:
        base, mine, theirs = (Registry.from_bytes(Path(p).read_bytes(), f"{args.path} ({side})")
                              for p, side in ((args.base, "base"), (args.ours, "ours"),
                                              (args.theirs, "theirs")))
        merged, conflicts = merge_registries(base, mine, theirs)
    except CsvhError as e:
        print(f"csvh: cannot merge {args.path}: {e}", file=sys.stderr)
        return EXIT_ERROR                       # %A stays "ours"; git marks a conflict
    if conflicts:
        for c in conflicts:
            print(f"csvh: {args.path}: {c}", file=sys.stderr)
        print(f"csvh: {args.path}: kept our side; choose with 'git checkout --ours|--theirs "
              f"{args.path}', then 'git add {args.path}'", file=sys.stderr)
        return EXIT_ERROR
    ours.write_bytes(merged.to_bytes())
    return EXIT_OK


def cmd_merge(args) -> int:
    _require_dry(args)
    repo = _repo()
    replay = {}
    for item in args.replay:
        ident, sep, action = item.partition("=")
        if not sep or not ident or not action:
            raise CsvhError(f"--replay {item}: expected ID=patch or ID=snapshot")
        replay[ident] = action
    r = wf.merge(repo, args.rev, clone=Path(args.clone) if args.clone else None, dry=args.dry,
                 message=args.message, install_command=install_command(),
                 detail=args.overrides, replay=replay)
    if args.overrides:
        return _print_overrides(args, repo, r.rebuilt.steps if r.rebuilt else [])
    if r.status == "up to date":
        print(f"already up to date: {args.rev} is contained in this branch")
        return EXIT_OK
    if r.side is None:
        print(f"fast-forward to {args.rev}" + (" (dry run: nothing written)" if args.dry else ""))
        return EXIT_OK
    for t in r.side.new_tables:
        print(f"new table {t.spec.name} ({t.spec.path}) from {args.rev}")
    for f in r.side.skipped:
        print(f"{f.entry.date}  {f.entry.table}  {f.entry.source}  already applied")
    if r.clone:
        _print_rebuilt(r.rebuilt, args.clone, args.dry)
    else:
        for s in r.rebuilt.steps:
            _print_step(s, args.dry)
        n = len(r.rebuilt.steps)
        print(f"{n} entr{'y' if n == 1 else 'ies'} of {args.rev} replayed at the tip"
              + (" (dry run: nothing written)" if args.dry else ""))
    if r.status == "conflicts":
        where = f" in {args.clone}" if r.clone else ""
        print(f"automatic merge failed{where}; fix the conflicts in {', '.join(r.unmerged)} "
              f"and run 'git commit'. To undo everything: 'git merge --abort', then "
              f"'git reset --keep {r.old_head[:10]}'", file=sys.stderr)
        return EXIT_ERROR
    if r.commit:
        print(f"merged {args.rev} (commit {r.commit[:10]})")
    elif r.status == "merged":
        print(f"merged {args.rev}: the replay reproduced its commits, so no merge commit "
              f"is needed")
    return EXIT_OK


def cmd_resolve(args) -> int:
    side = "ours" if args.ours else "theirs" if args.theirs else None
    for m in wf.resolve(_repo(), args.table, side):
        print(m)
    return EXIT_OK


def cmd_hook(args) -> int:
    repo = _repo()
    if args.name == "post-merge":              # the merge is made: warn, never fail
        for p in wf.post_merge(repo):
            print(f"csvh: warning: {p}", file=sys.stderr)
        return EXIT_OK
    if args.name == "pre-commit":
        problems = wf.pre_commit(repo)
    elif args.name == "pre-push":
        remote = args.args[0] if args.args else "origin"
        problems = [p for p in wf.pre_push(repo, remote, sys.stdin.read().splitlines())
                    if not p.warning]
    else:
        print(f"csvh: unknown hook {args.name}", file=sys.stderr)
        return EXIT_USAGE
    for p in problems:
        print(f"csvh: {p}", file=sys.stderr)
    if problems:
        print(f"csvh: {args.name} refused ({len(problems)} problem(s)); "
              "see 'csvh check'", file=sys.stderr)
        return EXIT_ERROR
    return EXIT_OK


# ---- parser -----------------------------------------------------------------------

def _encoding(value: str) -> str:
    try:
        return normalize_encoding(value)
    except CsvhError as e:
        raise argparse.ArgumentTypeError(str(e)) from None


def encoding_option(s, help_: str = "the file's encoding (default utf-8)") -> None:
    s.add_argument("--encoding", type=_encoding, default=UTF8, metavar="ENC",
                   help=help_ + ", e.g. cp1252 or latin-1")


def _date(value: str):
    try:
        return date_utc(value)
    except ValueError as e:
        raise argparse.ArgumentTypeError(str(e)) from None


def date_option(s, help_: str) -> None:
    s.add_argument("--date", type=_date, default=None, metavar="DATE", help=help_)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="csvh", description="Historized csv tables on top of git.")
    p.add_argument("--version", action="version",
                   version=f"csvh {__version__} ({describe_editions()})")
    p.add_argument("--no-pager", action="store_true", help="don't page output")
    p.add_argument("--color", choices=("auto", "always", "never"), default="auto")
    sub = p.add_subparsers(dest="command", required=True, metavar="COMMAND")

    def cmd(name, func, help_, internal=False):
        s = sub.add_parser(name, help=argparse.SUPPRESS if internal else help_,
                           description=help_)
        s.set_defaults(func=func)
        return s

    def table(s):
        s.add_argument("-t", "--table", help="table name (default: the only table)")

    def overrides_option(s):
        s.add_argument("--overrides", action="store_true",
                       help="with --dry: print every override as csv instead of the report "
                            "(what a replayed delivery sets back of the rewrite before it; "
                            "see docs/plan.md, 5e)")

    def head_option(s, what):
        s.add_argument("--head", type=_count_arg("all"), metavar="N",
                       help=f"only the latest N {what}, or 'all' (default: git config "
                            f"csvh.head, else {DEFAULT_HEAD}, in the text and table "
                            f"formats; all in csv and json)")

    def order_option(s, default):
        s.add_argument("--order", choices=("desc", "asc"), default=default,
                       help="newest first (desc, the default) or oldest first (asc)")

    def out(s, formats, default):
        s.add_argument("--format", choices=formats, default=default)
        if "table" in formats:
            s.add_argument("--cols", type=_count_arg("fit", "all"), metavar="N",
                           help="table format: show N columns, 'fit' as many as the terminal "
                                "is wide, or 'all' (default: git config csvh.cols, else fit); "
                                "key columns are always shown")
        s.add_argument("-o", "--output", metavar="FILE",
                       help="write to FILE (a bare name goes to .csvh/out/)")

    s = cmd("init", cmd_init, "set up csvh: inside a git repository prepare .csvh/, "
                                  "elsewhere create a standalone repository")
    s.add_argument("dir", nargs="?", default=".")

    s = cmd("git", cmd_git, "run git on csvh's repository (for standalone repositories)")
    s.add_argument("args", nargs=argparse.REMAINDER)

    cmd("install", cmd_install, "register filter, diff driver and hooks in this clone")

    s = cmd("create", cmd_create, "define a new, empty table; fill it with a delivery")
    s.add_argument("file", help="the table's csv file; it must not exist yet")
    s.add_argument("-k", "--key", help="comma separated key column(s)")
    cols = s.add_mutually_exclusive_group(required=True)
    cols.add_argument("--columns", metavar="C,...", help="comma separated column names")
    cols.add_argument("--like", metavar="FILE",
                      help="take the columns from the header of FILE (its rows are ignored)")
    encoding_option(s, "the encoding of the --like file")
    s.add_argument("--name", help="table name (default: the file name without .csv)")
    s.add_argument("--keep-originals", action="store_true",
                   help="also store the original bytes of every delivered file")
    s.add_argument("-m", "--message")

    s = cmd("rm", cmd_rm, "stop tracking a table (the csv stays in git)")
    table(s)
    s.add_argument("-m", "--message")

    s = cmd("mv", cmd_mv, "move or rename a table's file")
    table(s)
    s.add_argument("new_path")
    s.add_argument("-m", "--message")

    s = cmd("tables", cmd_tables, "list tables")
    out(s, ("text", "json"), "text")

    for name, help_ in DELIVERY_HELP.items():
        s = cmd(name, cmd_deliver, help_)
        table(s)
        src = s.add_mutually_exclusive_group(required=True)
        src.add_argument("--file",
                         help="csv file ('-' for stdin; a relative path is also looked up in "
                              ".csvh/inbox/)")
        if name == "snapshot":
            src.add_argument("--from", dest="from_rev", metavar="REV",
                             help="take the table's state at REV (a branch, tag or commit); "
                                  "the record keeps where it came from")
        s.add_argument("--dry", action="store_true", help="check and show the effect; write nothing")
        s.add_argument("--summary", action="store_true", help="with --dry: only the counts")
        s.add_argument("--label", default="", help="label for the delivery record")
        encoding_option(s)
        date_option(s, "the date the data is from (ISO 8601, e.g. 2024-01-31; default: now)")
        s.add_argument("-m", "--message", help="commit message")

    s = cmd("commit", cmd_commit,
            "deliver the edits of working files as patches, one commit per table (see "
            "docs/plan.md, 5e)")
    s.add_argument("-t", "--table", action="append", default=[],
                   help="table to commit (repeatable; default: the one changed table)")
    s.add_argument("--all", action="store_true",
                   help="commit every changed table, one commit each")
    s.add_argument("--dry", action="store_true", help="check and show the effect; write nothing")
    s.add_argument("--summary", action="store_true", help="with --dry: only the counts")
    s.add_argument("--label", default="", help="label for the delivery records (default: edit)")
    date_option(s, "the date the edit is from (ISO 8601, e.g. 2024-01-31; default: now)")
    s.add_argument("-m", "--message", help="commit message (the same for every table)")

    s = cmd("group-commit", cmd_commit,
            "deliver the edits of several tables as patches in one commit, for tables that "
            "must stay consistent with each other (see docs/plan.md, 5e)")
    s.add_argument("-t", "--table", action="append", default=[],
                   help="table to commit (repeatable; default: every changed table)")
    s.add_argument("--dry", action="store_true", help="check and show the effect; write nothing")
    s.add_argument("--summary", action="store_true", help="with --dry: only the counts")
    s.add_argument("--label", default="", help="label for the delivery records (default: edit)")
    date_option(s, "the date the edit is from (ISO 8601, e.g. 2024-01-31; default: now)")
    s.add_argument("-m", "--message", help="commit message")

    s = cmd("backfill", cmd_backfill,
            "deliver the dated snapshots of a manifest, oldest first (see docs/plan.md, 5c)")
    table(s)
    s.add_argument("--manifest", required=True,
                   help="csv with the columns date;file and optionally table;label;encoding "
                        "(files relative to the manifest)")
    s.add_argument("--dry", action="store_true", help="check every entry and show the effect; "
                                                      "write nothing")
    encoding_option(s, "the encoding of the listed files (default utf-8; the manifest's "
                       "encoding column overrides it)")
    s.add_argument("--clone", metavar="DIR",
                   help="needed when an entry lies before its table's last commit: build "
                        "the rewritten history in this new folder; this repository doesn't "
                        "change")
    overrides_option(s)

    s = cmd("history", None, "the history as a plan file (see docs/plan.md, 5c)")
    hsub = s.add_subparsers(dest="history_command", required=True, metavar="SUBCOMMAND")
    s = hsub.add_parser("export", help="write the history as a plan: one row per commit that "
                                       "changed the table",
                        description="write the history of a table (default: every table) as a "
                                    "plan: date;table;source;action;label, one row per commit "
                                    "that changed the table, each with the action keep")
    s.set_defaults(func=cmd_history_export)
    s.add_argument("-t", "--table", help="table name (default: every table)")
    out(s, ("csv", "json", "table"), "csv")
    s = hsub.add_parser("rebuild", help="build the history a plan describes, in a new clone",
                        description="build the history a plan describes (date;table;source;"
                                    "action[;label][;encoding]) in a new clone; this "
                                    "repository doesn't change. action: keep or drop for "
                                    "existing commits (commits that aren't deliveries: keep), "
                                    "new for snapshot files")
    s.set_defaults(func=cmd_history_rebuild)
    s.add_argument("--plan", required=True, help="the plan file (file sources are relative "
                                                 "to it)")
    s.add_argument("--clone", metavar="DIR", help="new folder for the rebuilt clone")
    s.add_argument("--dry", action="store_true", help="rebuild in a temporary clone, report, "
                                                      "and remove it")
    overrides_option(s)
    encoding_option(s, "the default encoding of snapshot files in the plan")
    s = hsub.add_parser("rebuilds", help="list the rebuild records on the current branch",
                        description="list the records that rebuilds left in this history: "
                                    "when, from which old tip, and what changed")
    s.set_defaults(func=cmd_history_rebuilds)
    out(s, ("text", "json"), "text")

    s = cmd("delivery", None, "work with deliveries")
    dsub = s.add_subparsers(dest="delivery_command", required=True, metavar="SUBCOMMAND")
    s = dsub.add_parser("show", help="rebuild a delivered change set",
                        description="rebuild a delivered change set from history")
    s.set_defaults(func=cmd_delivery_show)
    s.add_argument("id", help="delivery name or a unique prefix")
    out(s, ("csv", "json", "table"), "csv")

    cmd("status", cmd_status, "state of each table compared with HEAD")

    s = cmd("show", cmd_show, "the table at a revision or date")
    table(s)
    s.add_argument("rev", nargs="?")
    s.add_argument("--at", metavar="DATE", help="last commit at or before DATE")
    out(s, ("csv", "json", "table"), "csv")

    s = cmd("log", cmd_log, "commits that changed a table")
    table(s)
    s.add_argument("revs", nargs="*", metavar="REV", help="git revision range (default HEAD)")
    s.add_argument("--changes", action="store_true", help="show each commit's changes")
    head_option(s, "commits")
    order_option(s, "desc")
    out(s, ("text", "json"), "text")

    s = cmd("diff", cmd_diff, "row changes between revisions or a revision and the working file")
    table(s)
    s.add_argument("revs", nargs="*", metavar="REV")
    s.add_argument("--summary", action="store_true", help="only counts: +inserted -deleted ~updated")
    out(s, ("text", "csv", "json", "table"), "text")

    s = cmd("trace", cmd_trace, "history of particular rows, given by --key or --file")
    table(s)
    s.add_argument("-k", "--key", action="append", default=[], metavar="VALUE",
                   help="key of one row (repeatable); for a composite key the values in "
                        "key order, separated by ';', e.g. --key 'ZH;A-100'")
    s.add_argument("--file", help="csv with the key columns ('-' for stdin; a relative "
                                  "path is also looked up in .csvh/inbox/)")
    encoding_option(s)
    s.add_argument("revs", nargs="*", metavar="REV")
    head_option(s, "row changes")
    order_option(s, "desc")
    out(s, ("text", "csv", "json", "table"), "text")

    s = cmd("timeline", cmd_timeline, "the whole history as one table of row versions")
    table(s)
    s.add_argument("revs", nargs="*", metavar="REV")
    out(s, ("csv", "json", "table"), "csv")

    s = cmd("compare", cmd_compare, "compare two histories of a table by content")
    table(s)
    s.add_argument("rev_a")
    s.add_argument("rev_b")
    out(s, ("text", "json"), "text")

    s = cmd("check", cmd_check, "validate committed tables (canonical, keys, fixed properties)")
    s.add_argument("revs", nargs="*", metavar="REV", help="git revision range (default HEAD)")

    s = cmd("merge", cmd_merge,
            "merge a branch with deliveries: replay its entries by date, then the merge "
            "commit (see docs/plan.md, 5d)")
    s.add_argument("rev", metavar="REV", help="the branch or commit to merge")
    s.add_argument("--clone", metavar="DIR",
                   help="needed when an entry of REV lies before its table's last commit "
                        "here: build the rewritten history in this new folder; this "
                        "repository doesn't change")
    s.add_argument("--dry", action="store_true", help="replay everything and show the "
                                                      "effect; write nothing")
    overrides_option(s)
    s.add_argument("--replay", action="append", default=[], metavar="ID=ACTION",
                   help="replay REV's delivery ID as a patch (its changed cells only) or "
                        "confirm it as a snapshot; needed for a snapshot --from delivery that "
                        "sets back what this branch changed (see docs/plan.md, 5e); repeatable")
    s.add_argument("-m", "--message", help="message of the merge commit")

    s = cmd("resolve", cmd_resolve,
            "apply the decisions in .csvh/conflicts/<table>.csv after a merge and stage the table")
    s.add_argument("-t", "--table", help="table name (default: every table with conflicts)")
    g = s.add_mutually_exclusive_group()
    g.add_argument("--ours", action="store_true", help="decide undecided conflicts for our side")
    g.add_argument("--theirs", action="store_true",
                   help="decide undecided conflicts for their side")

    s = cmd("filter-clean", cmd_filter_clean, "git clean filter", internal=True)
    s.add_argument("path")
    s = cmd("diff-driver", cmd_diff_driver, "git diff driver", internal=True)
    s.add_argument("args", nargs="*")
    s = cmd("merge-driver", cmd_merge_driver, "git merge driver", internal=True)
    for a in ("base", "ours", "theirs", "path"):
        s.add_argument(a)
    s = cmd("merge-registry", cmd_merge_registry, "git merge driver for tables.json",
            internal=True)
    for a in ("base", "ours", "theirs", "path"):
        s.add_argument(a)
    s = cmd("hook", cmd_hook, "git hook", internal=True)
    s.add_argument("name")
    s.add_argument("args", nargs="*")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.command not in NO_REPO_NEEDED:
            _check_install()
        return args.func(args)
    except EditionError as e:
        print(f"csvh: error: {e}", file=sys.stderr)
        return EXIT_EDITION
    except ConstantViolation as e:
        print(f"csvh: error: {e}", file=sys.stderr)
        return EXIT_CONSTANT
    except GitError as e:
        print(f"csvh: error: {e}", file=sys.stderr)
        return EXIT_GIT
    except CsvhError as e:
        print(f"csvh: error: {e}", file=sys.stderr)
        return EXIT_ERROR
    except BrokenPipeError:
        return EXIT_OK
    finally:
        _open_repos.close()


def _check_install() -> None:
    """Warn about a clone without (current) drivers; stop if a newer csvh set it up."""
    try:
        repo = _repo()
        level = repo.install_level()
        recorded = repo.install_level(recorded=True)
    except CsvhError:
        return
    require_install_level(recorded)
    try:
        has_tables = bool(repo.registry())
    except CsvhError:
        return
    if not has_tables:
        return
    if level is None:
        warn("csvh drivers not installed in this clone; run 'csvh install'")
    elif level < INSTALL_LEVEL:
        warn("csvh drivers outdated in this clone; run 'csvh install'")
