# History views

All views print to stdout. `-o NAME` writes to `.csvh/out/NAME` (gitignored)
instead; a path with a directory is written as given. Revisions are git
revisions (`HEAD~3`, `main`, a commit id, `A..B` ranges where noted).

`--format table` (`show`, `timeline`, `delivery show`, `history export`,
`diff`, `trace`) shows as many columns as fit the terminal, always including the key, and
says how many it left out; `--cols N` or `--cols all` changes that. The
defaults of `--head` and `--cols` can be set with `git config csvh.head` and
`git config csvh.cols`.

Diff notation used throughout: `+` inserted row, `-` deleted row, `~` updated
row, followed by the key, then the cells:

```
~ sku=B-200  price: 0.40 -> 0.42
+ sku=F-600  currency=CHF, name=Lock nut M8, price=0.25
- sku=C-300  currency=CHF, name=Washer M8, price=0.05
```

`''` is an empty value. Counts are written `+I -D ~U`.

## status

```
$ csvh status
on branch main, edition 1
prices (data/prices.csv): modified +0 -0 ~1
```

Other states: `clean`, and `[unresolved conflicts; run 'csvh resolve']`.

## log

Commits that changed the table, newest first (`--order asc` for oldest
first), along the **first-parent**
history (a merge commit shows what the merge brought in; commits that didn't
change the table are left out). Each line says whether the commit was a
delivery (with its record name), the table's `create` (no rows yet), a
`merge` (a merge commit that changed the table), or a hand edit (rows
changed by a plain `git commit`, without a delivery record).

```
$ csvh log
81ba1b3005  2026-04-01 08:00  +1 -0 ~1  Supplier X, full list April  (delivery 20260401T060000Z-fe4019-supplier-x)
b4298d179d  2026-03-03 10:00  +0 -0 ~1  Bolt price correction  (hand edit)
```

`--changes` adds the row changes under each commit. `--format json` gives
`commit`, `date`, `subject`, `kind` (`delivery`, `create`, `merge` or `hand edit`),
`delivery` (or null), `summary`
(`inserted`/`deleted`/`updated`), `from` for a `snapshot --from`, `group` (the
other tables) for a group commit, and `changes` with `--changes`. Takes a
revision range (default HEAD).

The text shows only the **latest 27 commits** and then a line
`… N older commits not shown (--head all shows them)`. `--head N` shows the
latest N, `--head all` every commit. `--format json` gives every commit unless
`--head` is given.

## show

The table at a state. Default csv in canonical form (columns sorted by
name, rows by key).

```
csvh show                       # HEAD
csvh show HEAD~3
csvh show --at 2026-03-10       # the table's last commit at or before the date
csvh show --format table        # aligned, for reading; only the columns that fit the terminal
csvh show --format json
```

## diff

```
csvh diff                       # HEAD vs the working file
csvh diff A                     # A vs the working file
csvh diff A B                   # between two commits
csvh diff A B --summary         # +2 -2 ~1
csvh diff A B --format csv      # change set with _op column (feed to csvh apply)
csvh diff A B --format json     # [{op, key, old, new, cells:[{column, old, new}]}]
csvh diff A B --format table    # table of differences, for reading
```

`--format table` of `diff` and `trace` is a **table of differences**: one
aligned row per change with `_op` and the table's columns. Inserts show the
new row, deletes the old one; an update shows the key and `old -> new` in the
changed cells, and leaves the unchanged cells empty. The key columns and the
changed columns are always shown.

Plain `git diff` and `git log -p` also show row diffs, through csvh's diff
driver.

## trace

The history of particular rows, named by `--key` (or `-k`, repeatable) or by a key
file. For a composite key, give the values in key order as a csv line:
`--key 'ZH;A-100'` (quote it for the shell). Many keys go in a csv with the
key columns: `--file keys.csv` (kept in `.csvh/inbox/`), or `--file -` for
stdin. `--key` and `--file` can be combined.

```
$ csvh trace --key A-100
88fc74024c  2026-03-09 08:00  ~ sku=A-100  price: 0.15 -> 0.16  (delivery 20260309T070000Z-d1aa05-supplier-x)
6329371d9c  2026-03-02 09:00  + sku=A-100  currency=CHF, name=Nut M8, price=0.15
```

`--format csv|json|table` (table: a table of differences with `_commit`,
`_date`, `_delivery` in front, see diff), optional revision range. Like
`log`, the text and table show only the latest 27 changes (`--head N|all`);
csv and json give every change unless `--head` is given. Newest first;
`--order asc` prints oldest first (`--head` still keeps the latest).

## timeline

The whole history as one table of **row versions**: the table's columns plus
`_valid_from`, `_valid_to`, `_from_commit`, `_to_commit`, `_delivery`.

- empty `_valid_to`: the version is still current;
- empty `_delivery`: the version came from a hand edit.

Best source for questions like "what was the price of A-100 on March 20?",
or for loading the history into pandas/SQL:

```
csvh timeline -o timeline.csv            # -> .csvh/out/timeline.csv
```

A version is valid at time T if `_valid_from <= T` and (`_valid_to` is empty
or `T < _valid_to`). Timestamps are ISO 8601 with offset.

## delivery show

Rebuilds a delivered change set from its record. See
[deliveries.md](deliveries.md#delivery-records).

## history export

The history as a plan: one row per first-parent commit that changed the
table or added one of its delivery records. Unrelated commits aren't listed.
Without `-t`, every table, grouped by name; within a table, commit order.

```
$ csvh history export -t products
date;table;source;action;label
2024-02-29T00:00:00Z;products;delivery:20240229T000000Z-afa4d4-erp;keep;erp
2024-03-31T00:00:00Z;products;delivery:20240331T000000Z-511f15-erp;keep;erp
2026-12-16T03:09:07Z;products;commit:f20060ea66c9bf60d11218c3a88335338d17f002;keep;
```

`date` is the commit date (UTC). `source` is `delivery:<id>` for a delivery,
or `commit:<sha>` for anything else that changed the table's rows (a hand
edit, a merge). `action` says what a rebuild does with the row; export writes
`keep` everywhere. The table's empty `create` commit isn't listed. `--format json|table` available.

## history rebuild

Builds the history an edited plan describes, in a **new clone**; this
repository doesn't change. In the plan you can:

- re-date or move a delivery (change its `date`),
- drop a delivery (set its `action` to `drop`),
- replay a delivery as a **patch** (`action` = `patch`): only the cells it
  changed carry over, merged per cell like a hand edit, instead of its whole
  snapshot or change set. Its record becomes a patch record (`command` `patch`,
  `was` = the old command),
- confirm a snapshot delivery as a snapshot (`action` = `snapshot`; see below),
- add a snapshot file (`source` = a path relative to the plan, `action` =
  `new`; optional `encoding` column).

Every commit of the table needs its row: a deleted row is an error, not a
drop. A group commit (`csvh group-commit`) has a row per table; give them
the same date and action, and it moves or drops as one commit. `commit:` rows (hand edits, merges) must stay, with their dates and
the action `keep`. The
commits after the first change are rewritten: snapshots are their own rows,
change-set deliveries are applied again with their command and strict
checks, hand edits and merges carry over only the cells they changed.

```
$ csvh history export > plan.csv
$ echo "2024-02-15;products;extracts/late.csv;new;erp" >> plan.csv
$ csvh history rebuild --plan plan.csv --clone ../products-rebuilt --dry
2024-02-15T00:00:00Z  products  extracts/late.csv  new  +0 -0 ~1
rebuilt from 2b5bdfe269 on: 3 commit(s) rewritten (dry run: nothing written)
$ csvh history rebuild --plan plan.csv --clone ../products-rebuilt
```

A replayed delivery can set back what the rewrite changed before it: a later
snapshot restores a cell the inserted snapshot corrected, or deletes a row it
added. These **overrides** are printed under the entry
(`overrides delivery:<id>: +restored -deleted ~cells`) and stored in the
rebuild record. `--dry --overrides` prints each one as csv (`_table;_key;
_entry;_kind;_column;_before;_rewritten;_replayed`); `backfill` and
`csvh merge` take the same option. An override is not an error: a snapshot
straight from the source may be right to set the value back, one made from
the table's own earlier state is not. Give such a delivery the action `patch`.

One case is refused: a `snapshot --from` delivery took another state of the
table, so when it has overrides the rebuild stops and asks for its action:
`patch` (keep only what it changed) or `snapshot` (take its rows anyway).

A failure (e.g. `cell conflict at key (id=1), column w`, or an `insert` of a
key the new snapshot already has) aborts without creating the clone. Every
commit from the first change on gets a new id, also unrelated ones: replacing
a pushed history with the clone means a force push.

The clone's last commit is `csvh: rebuild record` (also after
`backfill --clone`). It adds `.csvh/rebuilds/<time>-<old tip>.json` and a copy
of the plan used: the command, the old tip, `base` (the last commit kept), the
changed entries, and an old → new map of every rewritten commit, with whether
the old one was signed. The local ref `refs/csvh/rebuilt/<old tip>` keeps the
old commits reachable in the clone. `--dry` and unchanged plans write no
record. Never edit or delete these files: `csvh check` reports it, and also a
rebuild record whose commit was rewritten without a later record (a plain
`git rebase` over it).

## history rebuilds

```
$ csvh history rebuilds
2026-12-16T14:00:00Z  backfill  old tip 5d90233dc5  base 4399827148  4 commit(s) rewritten  (20261216T140000Z-5d90233dc5)
    2026-03-15T00:00:00Z  prices  2026-03-15.csv  new
    2026-05-31T00:00:00Z  prices  2026-05.csv  new
```

One block per record on the current branch, oldest first. `--format json`
gives the records themselves, plus `name` and `commit`.

## compare

Lines up the first-parent histories of two revisions **by content**. Commit
ids don't matter; equal table states count as the same state.

```
$ csvh compare main catalog-cleanup
prices: main has 5 state(s), catalog-cleanup has 4
common history: 3 state(s), last: c57232023b Merge branch 'catalog-cleanup'
diverged: 2 later state(s) in main, 1 in catalog-cleanup
```

Or `the histories are identical in content`. Works across repositories after
`git fetch <url> main:refs/remotes/other/main`. `--format json` available.

## check

```
$ csvh check            # or: csvh check A..B
ok
```

Validates committed history: tables canonical, recorded column set, unique
keys, fixed properties unchanged, every delivery record replays to exactly
the committed table. Belongs in CI; it catches commits from clones that
never ran `csvh install`.
