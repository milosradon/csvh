---
name: csvh
description: Use csvh, the command line tool that keeps the history of csv tables in git and treats them as tables (rows matched by key, row and column order ignored). Use it whenever a repository has a .csvh/ folder or `filter=csvh` lines in .gitattributes, or the user mentions csvh, deliveries, change sets, or the history of a csv table. Covers setup, editing tracked tables, applying delivery files (insert/update/upsert/delete/apply/snapshot), converting incoming files (Excel, other csv dialects, column names, value conventions) into change sets, the history views (log, show, diff, trace, timeline, compare, check), and merge conflicts.
---

# csvh

csvh keeps csv tables in git and treats them as **tables**, not text:

- Two versions are identical if they differ only in **row order** or
  **column order**. Sorting the file is not a change.
- Diffs, merges and history are about **rows and cells**, matched by the
  table's **key**: `~ sku=B-200  price: 0.40 -> 0.42`.
- Incoming files are applied as **deliveries**: exactly one commit each, with
  a delivery record of what was delivered and where it came from.

The history *is* git history. Branches, merges, push and pull are plain git.

## Orient yourself first

```
csvh tables            # name, path, key, storage of every table
csvh status            # per table: clean, modified +I -D ~U, or pending conflicts
```

Commands that act on one table take `-t/--table NAME`; it may be left out
when the repository has only one table.

If a command prints `warning: csvh drivers not installed in this clone`, run
`csvh install` once (it registers the git filter, diff and merge drivers and
the hooks in `.git/config`, which git never clones). Do this before
committing or merging anything; without it git commits the table
uncanonicalized and merges it line by line.

If there is no `.git` but there is `.csvh/git`, the repository is
**standalone**: run every git command as `csvh git <args>` instead of `git`.

## File format

- Separator `;`, encoding UTF-8, first line is the header. A file in another
  encoding is read with `--encoding ENC` (see below); csvh stores UTF-8.
- Cell values must not contain newlines.
- A table's name, key columns, column set and storage mode are **fixed**
  when it is added. Adding, removing or renaming a column, or changing the
  key, is an error. Tell the user rather than working around it.

## Rules for agents

1. **Dry-run every delivery first** (`--dry`) and read the output before
   running it for real. Look especially for new rows (`+`) with empty cells:
   a change set may omit columns, and for a new row the omitted cells become
   empty.
2. **Keep scratch files out of the work tree.** Put input files (delivery
   files, key files for `trace`) in `.csvh/inbox/` and write views with
   `-o NAME` (goes to `.csvh/out/NAME`). Both folders are gitignored. For
   deliveries you can also pipe the change set: `--file -` reads stdin.
   csvh warns `... may get committed` about files elsewhere in the work
   tree.
3. **Never hand-edit csvh's metadata**: `.csvh/tables.json`,
   `.csvh/deliveries/`, `.gitattributes` lines with `filter=csvh`. Use the
   commands (`create`, `rm`, `mv`, deliveries).
4. **Read machine output, not text output.** Views take
   `--format csv|json` (see each command's `--help`); parse those instead of
   the aligned text. Pass `--no-pager` (a global option, before the command)
   if output might be paged. The text of `log` and `trace` (and the table
   of `trace`) shows only the latest 27 entries, and `--format table` only the columns that fit the
   terminal; csv and json are complete. The user may have changed these
   defaults (`git config csvh.head`, `csvh.cols`), so don't conclude from
   the text that there is nothing older.
5. **Verify before committing an edit**: `csvh diff` shows exactly which
   rows and cells changed. Commit it with `csvh commit`, not plain git: it
   becomes a patch delivery, which a later rebuild or merge replays cell by
   cell. The pre-commit hook refuses a plain `git commit` of changed rows;
   don't get past it with `--no-verify` unless the user asks for a hand edit.
6. **Never write conflict markers** into a table. Merge conflicts are decided
   in `.csvh/conflicts/<table>.csv` and applied with `csvh resolve`.
7. Prefer a delivery over a hand edit when the change comes from a file
   someone sent: the delivery record keeps its provenance (`--label`).
8. **Transform originals with a script, never by hand, and never in place.**
   When an incoming file isn't already a change set in the table's form,
   see [Files that need transforming](#files-that-need-transforming).
9. Run `csvh check` after anything unusual (merges, history surgery, commits
   from clones without csvh). It should print `ok`.

Errors go to stderr as `csvh: error: …`. Exit codes: 0 ok, 1 error, 2 usage,
3 git failed, 4 a fixed table property (key, columns, name) is violated,
5 the repository or clone needs a different csvh (see below).

**Editions.** `.csvh/tables.json` records the repository's `edition`, the
version of csvh's file layout; `csvh --version` shows which editions the
installed csvh reads and writes. Exit code 5 with `upgrade csvh` means the
repository (or this clone's setup) is newer than the installed csvh: stop
and tell the user, who needs a newer csvh. With `run 'csvh upgrade'` the
repository is too old for this csvh to change: converting it is the user's
decision. Never edit `edition`, `csvh.install` in the git config, or the
hooks by hand to get past this error.

## Two ways to change a table

**Edit** the working file, then deliver the edit as a patch:

```
# edit data/prices.csv (any row/column order is fine)
csvh diff                               # ~ sku=B-200  price: 0.40 -> 0.42
csvh commit -m "Bolt price correction"
```

With several changed tables, name them (`-t`, repeated) or pass `--all`:
one commit per table. If the tables must agree with each other (keys
referring between them), use `csvh group-commit` instead: one commit for all.

**Delivery**, from a csv file. One command = one commit:

```
csvh upsert --file week10.csv --dry
csvh upsert --file week10.csv --label supplier-x -m "Supplier X, week 10"
```

| Command | File holds | Precondition per row | Missing columns |
|---|---|---|---|
| `insert` (`append`) | key + any columns | key is new | empty |
| `update` | key + any columns | key exists | keep their value |
| `upsert` | key + any columns | none | kept (existing row) / empty (new row) |
| `delete` | key columns (others ignored) | key exists | — |
| `apply` | key + columns + `_op` column | per `_op` (`insert`, `update`, `upsert`, `delete`) | as above |
| `snapshot` | exactly the table's columns | none; rows not in the file are deleted | not allowed |
| `snapshot --from REV` | the table's state at REV (no file) | none; as `snapshot` | — |

If any row fails its precondition, nothing is written. The row commands
reject a file with an `_op` column; use `apply` for mixed operations.
Deliveries are refused while a table has pending merge conflicts.

Details, delivery records and options: [references/deliveries.md](references/deliveries.md).

## Files that need transforming

Delivered files are often not a change set yet: Excel or another csv
dialect or encoding, other column names, other conventions for numbers,
dates, booleans, blanks or keys. Cells are compared as exact strings, so
`0.4` vs `0.40` is an update, and `a-100` vs `A-100` is a new row. Before
converting:

- Leave the original untouched in `.csvh/inbox/`; write the converted file
  next to it or pipe it to `--file -`.
- Look at `csvh tables --format json` and `csvh show --format csv` and
  convert to the conventions the table already uses. Read sources as text
  only (pandas: `dtype=str, keep_default_na=False`).
- Leave out table columns the source doesn't have. An empty column in an
  update blanks every value. Columns the table doesn't have can't be added.
- Ask the user about ambiguous mappings, the meaning of blanks, and key
  lookups. Convert representations; don't correct data.
- Prefer `update` over `upsert` when only existing rows should change, so
  a badly converted key fails instead of adding a row.
- If only the encoding is wrong, don't convert: pass `--encoding cp1252`
  (or whatever it is) with the original file. Then the record hashes the
  original bytes. Otherwise name the original file in `-m`: the delivery
  record hashes the converted file, not the original.
- Check row counts and the dry run. Many `~` means a convention mismatch,
  unexpected `+` means a key mismatch. Report the mapping, conversions and
  dropped rows or columns before the real delivery.

Pitfalls per format, column and convention, and a checklist:
[references/transforming.md](references/transforming.md).

## Answering questions about the history

| Question | Command |
|---|---|
| which commits changed the table, edit or delivery? | `csvh log [--changes]` |
| what did the table look like then? | `csvh show REV`, `csvh show --at DATE` |
| what changed between two states? | `csvh diff A B [--summary] [--format csv\|json]` |
| what is uncommitted? | `csvh diff` (HEAD vs working file) |
| how did particular rows evolve? | `csvh trace --key ID` (or `--file KEYS.csv`) |
| full history as data (row versions with validity spans) | `csvh timeline [-o FILE]` |
| what exactly did a delivery contain? | `csvh delivery show ID_PREFIX` |
| do two branches/clones hold the same history? | `csvh compare A B` |
| is the committed history sound? | `csvh check [A..B]` |

Output formats and how to read them: [references/history.md](references/history.md).

## Branches, merges, conflicts

**A branch whose deliveries are all edits** (`csvh commit`, patches) **is
rebased**: on the branch, `git rebase main`, then on main
`git merge --ff-only BRANCH`. Each edit is replayed cell by cell and stays
its own commit; a cell changed on both sides stops the rebase with a
conflict file (below; in a rebase `_ours` is main, `_theirs` the edit),
then `csvh resolve` and `git rebase --continue`.

**A branch with deliveries of files is merged with `csvh merge BRANCH`**,
never with plain `git merge` or a rebase. It replays the branch's deliveries (with their dates and
strict checks) and hand edits on the current branch, then makes the merge
commit. If one of them is dated before the table's last commit here, it
needs `--clone DIR` (the result is built in a new clone). A plain git merge
of such a branch is reported by the hooks and `csvh check`; undo it with
`git reset --keep HEAD^` and use `csvh merge` (or the rebase, as the
message says).

For branches with hand edits only (`--no-verify`), use plain git. The csvh merge driver merges by key, cell by cell, so changes
to different cells of the same row combine cleanly. When both sides change
the same cell, git reports a conflict, the table stays a valid csv, and the
decisions go into `.csvh/conflicts/<table>.csv`:

```
sku;_kind;_column;_base;_ours;_theirs;_resolved
A-100;cell;price;0.18;0.20;0.19;
```

Fill `_resolved` (`ours`, `theirs`, `base`, `=<literal>`; for
`delete-modify`: `keep`, `delete`), then `csvh resolve` and
`git commit --no-edit`. Don't decide a conflict on the user's behalf unless
they told you which side wins.

Details: [references/merging.md](references/merging.md).

## Setting up a new table

```
csvh install                             # once per clone (inside a git repo)
csvh create data/prices.csv --key sku --like export.csv -m "Track the price list"
csvh snapshot -t prices --file export.csv   # the first rows are a delivery too
csvh create data/stock.csv --key site,sku --columns site,sku,qty   # composite key
```

`csvh init` sets up a repository before its first table: inside git it
creates `.csvh/` with the ignored `.csvh/inbox/` and runs `csvh install`;
outside any git repository it creates a standalone one. Then `csvh create`
defines the table: its file (which must not exist yet), key and columns,
given with `--columns` or taken from the header of `--like FILE` (with
`--encoding` if needed). It commits an empty table; all rows arrive by
deliveries, the first one included, so every state has a delivery record.
To put an existing csv under csvh, move it away, create the table at its
path and deliver the file with `csvh snapshot`. Choose the key with care: it can't be changed later, must be
unique per row, and decides how rows are matched in diffs, deliveries and
merges. `--keep-originals` also commits the original bytes of every delivered
file. `csvh rm` stops tracking a table, `csvh mv NEWPATH` moves its file.
