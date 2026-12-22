# csvh
Historized csv tables on top of git

csvh keeps the history of csv tables in git, and treats them as **tables**,
not text:

- Two versions count as identical if they differ only in **row order** or
  **column order**. Sorting the file in a spreadsheet is not a change.
- Diffs, merges and history are about **rows and cells**, matched by a key:
  `~ sku=B-200  price: 0.40 -> 0.42`.
- Incoming files from suppliers or other systems are applied as
  **deliveries**: one commit each, with a record of what was delivered and
  where it came from.

csvh works inside an ordinary git repository, next to your other files.
Branches, push and pull are plain git; so are merges, except for branches
that carry deliveries, which `csvh merge` merges. Tables that don't live in a
git repository get a standalone repository instead.

## Install

```
pip install -e .
```

Requires Python ≥ 3.10 and `git` on the PATH.

## Quick start

```
cd my-repo                               # any git repository
csvh install                             # once per clone: git drivers and hooks
csvh create data/prices.csv --key sku --like export.csv   # an empty table
csvh snapshot --file export.csv          # its first rows: a delivery, one commit

# edit by hand, then:
csvh status                              # changed rows, per table
csvh diff                                # ~ sku=B-200  price: 0.40 -> 0.42
csvh commit -m "Bolt price correction"   # the edit as a patch delivery

# or apply a delivered file as one commit:
csvh upsert --file week10.csv --dry      # check and show the effect
csvh upsert --file week10.csv --label supplier-x

csvh log --changes                       # history with row changes
csvh show --at 2026-03-10                # the table at a date
```

csv files use `;` as the separator and UTF-8. Cell values can't contain
newlines. Incoming files in another encoding are read with `--encoding`, e.g.
`csvh upsert --file supplier.csv --encoding cp1252`; csvh stores them in
UTF-8.

## Examples

- [Example 1](docs/example-1.md): a price list fed by supplier deliveries.
  Covers setup, hand edits, every kind of delivery, and all the history views.
- [Example 2](docs/example-2.md): branches, rebasing edits cell by cell,
  resolving conflicts, comparing histories, fresh clones, and standalone mode.
- [Example 3](docs/example-3.md): a history built from dated extracts.
  Covers `backfill`, how dates show in the views, extracts that turn up late,
  rebuild records, and correcting a history with `history export` and
  `history rebuild`.

## Commands

Commands that act on one table take `-t/--table`, which defaults to the only
table. Views print to stdout. They take `--format text|csv|json|table` where
it makes sense, and `-o NAME` to write to `.csvh/out/NAME`.

| Group | Command | Purpose |
|---|---|---|
| setup | `csvh install` | once per clone: filter, diff and merge drivers, pre-commit, post-merge and pre-push hooks |
| | `csvh init` | set up csvh: in a git repository prepare `.csvh/` and its inbox; elsewhere create a standalone repository |
| | `csvh git <args>` | run git on the standalone repository |
| tables | `csvh create FILE --key COLS --columns C,… \| --like F` | define an empty table; deliveries fill it |
| | `csvh rm`, `csvh mv NEWPATH` | stop tracking a table, move its file |
| | `csvh tables` | list tables with path, key and storage |
| deliveries | `csvh insert\|update\|upsert\|delete --file F` | change set with one operation (`append` = `insert`) |
| | `csvh apply --file F` | change set with an `_op` column per row |
| | `csvh snapshot --file F` | replace the whole table |
| | `csvh snapshot --from REV` | replace the whole table with its state at another branch or commit, recording where it came from |
| | `csvh backfill --manifest M [--clone DIR]` | deliver dated snapshots listed in a csv, oldest first; older ones go into a rebuilt clone |
| | `csvh commit [-t T]… \| --all` | deliver the edits of the working files as patches, one commit per table |
| | `csvh group-commit [-t T]…` | deliver the edits of several tables as patches in one commit, for tables that must agree |
| | `csvh delivery show ID` | rebuild a delivered change set |
| working file | `csvh status` | per table: clean, changed, or pending conflicts |
| history | `csvh log [REV…] [--changes]` | commits that changed the table, with row counts |
| | `csvh show [REV \| --at DATE]` | the table at a state |
| | `csvh diff [A [B]] [--summary]` | row changes between states, or HEAD vs the working file |
| | `csvh trace --key ID` | the history of particular rows (`--key`, short `-k`, repeats; `--file KEYS.csv` for many) |
| | `csvh timeline` | the whole history as one table of row versions |
| | `csvh compare A B` | compare two histories by content |
| | `csvh history export` | the history as a plan: one row per delivery or other commit of a table |
| | `csvh history rebuild --plan P --clone DIR` | build the history an edited plan describes in a new clone (insert, move, drop deliveries) |
| | `csvh history rebuilds` | the rebuild records: when a history was rewritten, from which old tip, what changed |
| | `csvh check [A..B]` | validate the committed history |
| merging | `csvh merge REV [--clone DIR]` | merge a branch with deliveries: its deliveries are replayed by date on this branch, then the merge commit |
| | `csvh resolve [--ours\|--theirs]` | apply conflict decisions and stage the table |

The delivery commands share `--dry [--summary]` (show the effect, write
nothing), `--label` (the source, kept in the delivery record), `--date` (the
date the data is from, for building a history from old extracts) and `-m` (the commit message). A bare `--file` name that isn't in the current directory is
looked up in `.csvh/inbox/`.

## How it works

- **Git does the storage.** `csvh create` adds a line to `.gitattributes` that
  routes the table through three git drivers, which `csvh install` registers:
  - a **clean filter** stores the table in canonical form: columns sorted by
    name, rows sorted by key. Reordering the working file therefore changes
    nothing for git.
  - a **diff driver** shows row changes in `git diff`.
  - a **merge driver** merges by key, cell by cell. A real conflict leaves a
    valid table plus a conflict file to fill in, instead of conflict markers.
    The same driver does the work when a branch with only **edits**
    (`csvh commit`) is rebased onto another with `git rebase`: each edit is
    replayed cell by cell and stays its own commit. A branch with deliveries
    of files is merged with `csvh merge`, which replays its deliveries on
    this branch with their dates and checks, so they stay deliveries in
    every view.
- **`.csvh/`** at the root of the work tree is tracked. It holds
  `tables.json` (name → path, key, columns) and the delivery records in
  `.csvh/deliveries/<table>/`. Its folders `inbox/`, `out/`, `conflicts/` and
  (standalone only) `git/` are ignored, so files you receive or export there
  are never committed by accident.
- **Fixed per table:** name, key columns, column set and storage mode. They
  define how history is compared, so changing them is an error for now.
- **Guarding the history:** git can't force a clone to run `csvh install`.
  The hooks check what you commit and push, and `csvh check` validates a
  range of history: canonical tables, columns, unique keys, and delivery
  records that replay exactly. Run `csvh check` in CI to catch commits from
  clones without csvh.

The full design is in [docs/plan.md](docs/plan.md). Sharded storage for very
large tables is planned but not implemented yet.

## For coding agents

`plugin/` is a Claude Code plugin with a skill that teaches agents to use
csvh: setup, deliveries, the history views and merge conflicts, plus rules
like dry-running every delivery and keeping scratch files in `.csvh/inbox/`.
Install it from this repository:

```
/plugin marketplace add <path or git url of this repository>
/plugin install csvh@csvh
```

`tests/test_plugin.py` checks that every csvh command is covered by it.

## Development

```
uv run pytest -q
```
