# Deliveries

A **delivery** applies one incoming csv file to one table as exactly one
commit. The commit holds the new table and a **delivery record**.

Terms:

- **change set**: a csv file of row changes (any subset of the columns, but
  always the key columns).
- **snapshot**: a csv file that is the whole new table.
- **delivered change set**: what the file contained.
- **effective change set**: what actually changed. A row delivered with the
  values it already has is delivered but changes nothing, so `csvh log`
  can show fewer changes than the file had rows.

## Options shared by all delivery commands

```
csvh insert|append|update|upsert|delete|apply|snapshot
    [-t TABLE] --file FILE [--dry [--summary]] [--label SOURCE] [--date DATE]
    [-m MESSAGE]
```

- `--file F`: a path or `-` for stdin. A relative path that isn't found
  from the current directory is looked up in `.csvh/inbox/`, which may have
  subfolders (`--file supplier/x.csv`). After a delivery from the inbox, the
  file moves to `.csvh/inbox/applied/` under the same relative path, never
  overwriting an earlier one.
- `--dry`: check the file and print the effect; write nothing.
  `--summary` prints only the counts `+I -D ~U`.
- `--label`: the source (supplier, system, person). Stored in the record and
  in the record's name.
- `--date`: the date the data is from, ISO 8601 (`2024-01-31`,
  `2024-01-31T18:00:00+01:00`; without a zone, UTC). It dates the commit, so
  `show --at`, `trace` and `timeline` use it, and it is stored as `as_of` in
  the record. It must not lie before the table's last commit, nor in the
  future. To build a history from old extracts, see `csvh backfill` below.
- `-m`: commit message. Without it, csvh writes one from the command, file
  name and counts, e.g. `delete discontinued.csv: +0 -1 ~0`.

## Workflow

```
$ cat .csvh/inbox/week10.csv
sku;price
A-100;0.16
D-400;0.90

$ csvh upsert --file week10.csv --dry
~ sku=A-100  price: 0.15 -> 0.16
+ sku=D-400  currency='', name='', price=0.90
+1 -0 ~1  (dry run: nothing written)
```

`D-400` is new and the file has only its price, so `currency` and `name`
would be empty (shown as `''`). Report that to the user instead of
delivering. With full rows:

```
$ csvh upsert --file week10.csv --label supplier-x -m "Supplier X, week 10"
delivered 20260309T070000Z-d1aa05-supplier-x to prices: +1 -0 ~1 (commit 88fc74024c)
```

Without a file on disk:

```
printf 'sku;price\nA-100;0.16\n' | csvh update --file - --label supplier-x
```

## The commands

- `insert` (alias `append`; row order has no meaning): every key must be
  new. Omitted columns are empty.
- `update`: every key must exist. Only the file's columns change; the others
  keep their values.
- `upsert`: update existing keys, insert new ones.
- `delete`: every key must exist. Only the key columns matter.
- `apply`: the file has an extra `_op` column with `insert`, `update`,
  `upsert` or `delete` per row. For a `delete` row, non-key cells can be
  empty:

  ```
  sku;name;price;currency;_op
  E-500;Spring washer M8;0.07;CHF;insert
  A-100;Nut M8;0.17;CHF;update
  D-400;;;;delete
  ```

- `snapshot`: the file must have exactly the table's columns. It replaces
  the table: rows missing from the file are deleted. Always dry-run it; the
  file itself doesn't say what it changes.
- `snapshot --from REV` (instead of `--file`): the table's state at another
  branch, tag or commit becomes the snapshot, dated now (or `--date`). Use it
  to adopt the result of a branch without its history, e.g. an experiment
  whose outcome replaces the table. The record keeps the commit (`"from"`),
  the label defaults to REV, and the commit message ends with a
  `Snapshot-From: <commit> (REV)` trailer; `csvh log` shows
  `from REV@<commit>`. The commit has one parent, so git doesn't regard REV
  as merged. To bring REV's deliveries over as deliveries, use `csvh merge`
  instead.

Errors (nothing is written):

```
csvh: error: insert: key already exists (sku=A-100)
csvh: error: stdin: unknown column(s): foo
csvh: error: stdin: duplicate key (site=1, sku=A)
csvh: error: column set differs from the table: missing column(s): name
```

The row commands reject a file with an `_op` column, unless the table itself
has an `_op` column (then only the row commands work). Deliveries are refused
while the table has pending merge conflicts.

## Edits: csvh commit

An edit of the working file is delivered as a **patch**: its changed cells,
against the table at HEAD.

```
$ csvh commit --dry                     # what the patch changes
$ csvh commit -m "Bolt price correction" [--date DATE] [--label L]
delivered 20261220T090000Z-afa4d4-edit to prices as a patch: +0 -0 ~1 (commit 5344f6601d)
```

- The working file must be a valid table (the table's columns, unique keys)
  and differ from HEAD in its rows; reordering alone is no change.
- One commit per table. With several changed tables, `csvh commit` stops
  and lists them: name them with `-t` (repeatable) or pass `--all`. All or
  nothing: if one table fails, nothing is committed and the edits stay.
- The record (`"command": "patch"`, label `edit` by default) keeps no values:
  `delivery show` gives the commit against its parent, with `_op`.
- On a rebuild or merge a patch is merged cell by cell: only the cells it
  changed carry over, and a cell changed on both sides fails the replay.
- Tables that must agree with each other (keys referring from one to the
  other) go into one commit with `csvh group-commit [-t T]…` (default: every
  changed table): one **group commit** with each table's patch record. `log`
  shows it with `group: <other tables>`; rebuilds and merges move, drop and
  replay it as a whole, so in a plan its rows need the same date and action.
  Only patches can share a commit.
- A full extract pasted into the working file is not an edit: deliver it
  with `snapshot --file`.
- A plain `git commit` of changed rows is refused by the pre-commit hook.
  `git commit --no-verify` still makes it: a **hand edit**, without a record.
  `csvh check` lists hand edits as warnings (exit code 0), `csvh log` shows
  them as `hand edit`, and rebuilds and merges replay them like patches.

## Building a history from old extracts: backfill

When extracts with known dates exist, `csvh backfill` delivers them as dated
snapshots, oldest first, one commit each. Create the table from the first
with `create`, then list all extracts in a manifest, the first one included: a csv with
the columns `date` and `file` (relative to the manifest), and optionally
`table`, `label` and `encoding` (that file's encoding, overriding
`--encoding`).

```
$ cat history.csv
date;file;label
2024-01-31;extracts/2024-01.csv;erp
2024-02-29;extracts/2024-02.csv;erp
2024-03-31;extracts/2024-03.csv;erp
$ csvh create products.csv --key id --like extracts/2024-01.csv
$ csvh backfill --manifest history.csv --dry
$ csvh backfill --manifest history.csv
```

`--dry` prints one line per entry (date, table, file, its effect such as
`+1 -0 ~1`, and the delivery's name) and then `3 to deliver, 0 already
applied`; the real run delivers them, oldest first.

- Row order in the manifest doesn't matter; the dates do. Two entries for one
  table on the same date are an error.
- Every file is checked before the first commit.
- An entry whose date and content are already in the history is skipped
  (`already applied`), so a manifest can grow and be run again. A different
  file for a date that already has a delivery is an error.
- Entries after the table's last commit are appended in place; unrelated
  commits don't count, so this works on top of newer work in the repository.
- An entry before the table's last commit rewrites history: it needs
  `--clone DIR`, and the result is built in that new clone (see
  `history rebuild` in [history.md](history.md)); this repository doesn't
  change.
- `-t TABLE` is the table for entries without a `table` column (default: the
  only table).

## Producing a change set from the history

`csvh diff A B --format csv` prints a change set with an `_op` column, ready
for `csvh apply` on another copy of the table:

```
$ csvh diff HEAD~1 HEAD --format csv
currency;name;price;sku;_op
CHF;Nut M8;0.18;A-100;update
CHF;Lock nut M8;0.25;F-600;insert
```

## Delivery records

Stored in `.csvh/deliveries/<table>/` and committed with the delivery.
Name: `<UTC time>-<first 6 hex of the file's sha256>-<label>`. The time is
the `--date` if one was given (`as_of` in the provenance), else the time of
the delivery.

```
{
  "columns": ["currency", "name", "price", "sku"],
  "command": "upsert",
  "had_op_column": false,
  "keys": "listed",
  "op": "upsert",
  "provenance": {
    "delivered_at": "2026-03-09T07:00:00Z",
    "filename": "week10.csv",
    "label": "supplier-x",
    "sha256": "d1aa05b1…"
  }
}
```

A snapshot's record holds only `command` and `provenance`. So does a patch's
(`"command": "patch"`, made when a rebuild replays a delivery as a patch, with
`"was"` naming the command it had): its delivered change set is its commit
against its parent.

The record doesn't store values: the delivered keys are in a `.keys.csv`
next to it, and the values come from the table at that commit. Together
they rebuild the delivered change set exactly:

```
$ csvh delivery show 20260316          # a unique prefix of the name is enough
currency;name;price;sku;_op
CHF;Nut M8;0.17;A-100;update
;;;D-400;delete
CHF;Spring washer M8;0.07;E-500;insert
```

`delivery show` takes `--format csv|json|table` and `-o`. A snapshot's
record keeps only provenance, because the delivered file is the resulting
table. To keep the original bytes as well, the table must have been added
with `--keep-originals` (files go to `.csvh/originals/`).

Don't edit or delete records: `csvh check` replays every delivery on its
parent commit and fails if the result differs from the committed table.
