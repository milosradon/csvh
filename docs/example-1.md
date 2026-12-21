# Example 1: a price list fed by supplier deliveries

This example follows one table through about a month of real work. A shop
keeps its price list in a git repository. Prices change in two ways: someone
edits the file by hand, or a supplier sends a csv file. Both are committed as
**deliveries**: one commit each, with a record of what came in. Along the way
you will see:

- how csvh plugs into an ordinary git repository, and how a table starts:
  defined by `create`, filled by a first delivery,
- why reordering rows or columns is not a change,
- how an edit by hand is committed with `csvh commit`,
- the four kinds of delivery: `upsert`/`update`/`insert`/`delete`, `apply`,
  and `snapshot`,
- the views that answer "what changed, when, and where did it come from?"

All output below is real csvh output. csvh's canonical csv uses `;` as the
separator, and so do all the files in this example.

---

## 1. Set up

Start with a git repository. `csvh init` registers csvh's git drivers
(once per clone) and prepares `.csvh/inbox/`, the folder for incoming files,
which git ignores. The current price list goes there; its rows and columns
can be in any order:

```
$ git init -b main shop && cd shop
$ csvh init
prepared /home/ana/shop/.csvh (put incoming files into .csvh/inbox/); it is committed with the first 'csvh create'
registered the csvh filter, diff and merge drivers in the git config
installed the pre-commit hook
installed the post-merge hook
installed the pre-push hook

$ cat .csvh/inbox/prices.csv
sku;name;price;currency
B-200;Bolt M8;0.40;CHF
A-100;Nut M8;0.15;CHF
C-300;Washer M8;0.05;CHF
```

Define the table. `--key` names the column(s) that identify a row, and
`--like` takes the columns from the list's header (`--columns` names them
directly). `csvh create` doesn't read any rows: it commits an empty table.

```
$ csvh create data/prices.csv --key sku --like .csvh/inbox/prices.csv
created table prices (data/prices.csv, columns: currency, name, price, sku; key: sku); fill it with a delivery, e.g. 'csvh snapshot -t prices --file FILE'

$ cat data/prices.csv
currency;name;price;sku
```

Rows always arrive by **deliveries**, the first ones too (sections 4 and 5
show them all). A `snapshot` delivery replaces the whole table with a file:

```
$ csvh snapshot --file prices.csv -m "Track the price list"
delivered 20260302T080000Z-60b8b4-prices to prices: +3 -0 ~0 (commit 74a8606803)
```

So even the first state of the table records where it came from. `csvh
create` wrote two small files that make the table work with git:

```
$ cat .gitattributes
/.gitattributes merge=union
/.csvh/tables.json merge=csvh-registry
/data/prices.csv filter=csvh diff=csvh merge=csvh

$ cat .csvh/tables.json
{
  "edition": 1,
  "tables": {
    "prices": {
      "columns": ["currency", "name", "price", "sku"],
      "keep_originals": false,
      "key": ["sku"],
      "path": "data/prices.csv",
      "storage": "file"
    }
  }
}
```

(`tables.json` is shown here with its lists folded onto one line.)

`"edition": 1` says which edition of csvh's file layout the repository uses.
A csvh that doesn't know that edition refuses to work on the repository
instead of misreading it; `csvh --version` names the editions it handles.

The `.gitattributes` line for `data/prices.csv` routes the file through csvh's
**clean filter**, **diff driver** and **merge driver**. (The other two
lines let branches that both add tables merge without conflicts: csvh merges
`tables.json` table by table, and git keeps the lines of both sides in
`.gitattributes`.) The clean filter stores the table in **canonical form**:
columns sorted by name, rows sorted by key. A delivery writes the working
file in that form too:

```
$ git show HEAD:data/prices.csv          # what git stores: canonical form
currency;name;price;sku
CHF;Nut M8;0.15;A-100
CHF;Bolt M8;0.40;B-200
CHF;Washer M8;0.05;C-300

$ cat data/prices.csv                    # your working file
currency;name;price;sku
CHF;Nut M8;0.15;A-100
CHF;Bolt M8;0.40;B-200
CHF;Washer M8;0.05;C-300
```

But you can keep the working file in whatever order you like.

> The key, the column set and the table name are fixed once the table is
> created. Choose the key carefully: it decides how rows are matched in diffs,
> deliveries and merges.

## 2. Order doesn't matter

Open the file in a spreadsheet, sort it by price, move the columns around and
save:

```
$ cat data/prices.csv
price;sku;currency;name
0.05;C-300;CHF;Washer M8
0.40;B-200;CHF;Bolt M8
0.15;A-100;CHF;Nut M8

$ git status --short

$ csvh status
on branch main, edition 1
prices (data/prices.csv): clean
```

Neither git nor csvh sees a change. The canonical form of the file hasn't
changed, so for git it is the same blob.

## 3. Edit by hand

Now change a value: the bolt costs 0.42, not 0.40.

```
$ csvh status
on branch main, edition 1
prices (data/prices.csv): modified +0 -0 ~1

$ csvh diff
~ sku=B-200  price: 0.40 -> 0.42
```

The diff is about **rows and cells**, not lines. `+` is an inserted row, `-`
a deleted one, `~` an updated one. Plain `git diff` shows the same thing,
because it goes through csvh's diff driver:

```
$ git diff
csvh diff data/prices.csv  (prices: +0 -0 ~1)
~ sku=B-200  price: 0.40 -> 0.42
```

A plain `git commit` of changed rows is refused by csvh's pre-commit hook:

```
$ git commit -am "Bolt price correction"
csvh: staged prices: a plain commit of changed rows is a hand edit: deliver it with 'csvh commit -t prices' (see docs/plan.md, 5e); 'git commit --no-verify' makes it anyway
csvh: pre-commit refused (1 problem(s)); see 'csvh check'
```

An edit is committed with `csvh commit`. It delivers the edit as a
**patch**: the cells it changed, against the table at HEAD. `--dry` shows
the patch first:

```
$ csvh commit --dry
prices:
~ sku=B-200  price: 0.40 -> 0.42
patch prices: +0 -0 ~1  (dry run: nothing written)

$ csvh commit -m "Bolt price correction"
delivered 20260303T090000Z-4cb095-edit to prices as a patch: +0 -0 ~1 (commit 2641ce84df)
```

Why not plain git? The commit also gets a small delivery record (section 4
shows one) saying that it is an edit. That matters when the history is
rewritten later, for example when an older extract is inserted before it
([example 3](example-3.md)): a patch carries over only the cells it changed,
instead of overwriting the whole table with what it looked like back then.

With several edited tables, name them with `-t` (one commit each), or use
`csvh group-commit` to put the edits of all of them into one commit.

## 4. A supplier's delivery

Suppliers send files. Put incoming files in `.csvh/inbox/`. Git ignores that
folder, so delivery files never end up in a commit by accident:

```
$ cat .csvh/inbox/week10.csv
sku;price
A-100;0.16
D-400;0.90
```

A delivery file is a **change set**: it can hold any subset of the table's
columns, but it must include the key. Always try a delivery with `--dry`
first. It checks the file and shows the effect without writing anything:

```
$ csvh upsert --file week10.csv --dry
~ sku=A-100  price: 0.15 -> 0.16
+ sku=D-400  currency='', name='', price=0.90
+1 -0 ~1  (dry run: nothing written)
```

The dry run catches a problem. `D-400` is a new product, and the file only
has a price for it, so its name and currency would be empty. For an existing
row, missing columns keep their values. A new row has no values to keep. Ask
the supplier for full rows:

```
$ cat .csvh/inbox/week10.csv
sku;name;price;currency
A-100;Nut M8;0.16;CHF
D-400;Hex key 5mm;0.90;CHF

$ csvh upsert --file week10.csv --dry
~ sku=A-100  price: 0.15 -> 0.16
+ sku=D-400  currency=CHF, name=Hex key 5mm, price=0.90
+1 -0 ~1  (dry run: nothing written)
```

That looks right. Deliver it. `--label` names the source, `-m` sets the
commit message:

```
$ csvh upsert --file week10.csv --label supplier-x -m "Supplier X, week 10"
delivered 20260309T070000Z-d1aa05-supplier-x to prices: +1 -0 ~1 (commit 74847bb412)
```

`week10.csv` isn't in the current directory, so csvh looked for it in
`.csvh/inbox/`. After the delivery, the file moves to `.csvh/inbox/applied/`.
Subfolders work the same way: `--file supplier-x/week10.csv` would be found
in `.csvh/inbox/supplier-x/` and moved to `.csvh/inbox/applied/supplier-x/`.

```
$ ls .csvh/inbox .csvh/inbox/applied
.csvh/inbox:
applied

.csvh/inbox/applied:
prices.csv
week10.csv
```

**A delivery is exactly one commit.** It contains the new table and a
**delivery record**:

```
$ git show --stat --format=%s HEAD
Supplier X, week 10

 .../prices/20260309T070000Z-d1aa05-supplier-x.json     | 18 ++++++++++++++++++
 .../prices/20260309T070000Z-d1aa05-supplier-x.keys.csv |  3 +++
 data/prices.csv                                        |  3 ++-
 3 files changed, 23 insertions(+), 1 deletion(-)
```

The record name is `<time>-<first 6 hex of the file's sha256>-<label>`. The
record says what was delivered and where it came from:

```
$ cat .csvh/deliveries/prices/20260309T070000Z-d1aa05-supplier-x.json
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
    "sha256": "d1aa05b1840c5b135db8413af838d19d0c1a13c75d4b6faa1fc32626578ebe40"
  }
}
```

The record doesn't store the delivered values. It stores the command, the
columns and, in the `.keys.csv` file, which keys were delivered. Together
with the table at that commit, this is enough to rebuild the delivered file
exactly (see [section 7](#7-delivery-records)). The sha256 identifies the
original file.

## 5. More kinds of delivery

### delete

A delete file needs only the key column:

```
$ cat .csvh/inbox/discontinued.csv
sku
C-300

$ csvh delete --file discontinued.csv --label supplier-x
delivered 20260312T130000Z-9815d1-supplier-x to prices: +0 -1 ~0 (commit 167bbe9a26)
```

Without `-m`, csvh writes a commit message from the command, the file name and
the counts.

### apply: several operations in one file

When one file mixes operations, add an `_op` column and use `apply`:

```
$ cat .csvh/inbox/week11.csv
sku;name;price;currency;_op
E-500;Spring washer M8;0.07;CHF;insert
A-100;Nut M8;0.17;CHF;update
D-400;;;;delete

$ csvh apply --file week11.csv --label supplier-x
delivered 20260316T070000Z-b48600-supplier-x to prices: +1 -1 ~1 (commit a58571dfd6)
```

`_op` can be `insert`, `update`, `upsert` or `delete`. The row commands
(`insert`, `update`, `upsert`, `delete`) reject a file that has an `_op`
column. Mixed operations belong in `apply`.

### When a delivery doesn't fit

Each operation checks its precondition: `insert` needs a new key, `update`
and `delete` need an existing one. If any row fails, nothing is written:

```
$ csvh insert --file bad.csv
csvh: error: insert: key already exists (sku=A-100)
```

(`append` is an alias of `insert`. Row order has no meaning, so there is no
"end" to append to.)

### snapshot: the supplier sends the whole list

Sometimes a supplier sends the complete list instead of changes. `snapshot`
replaces the table: rows missing from the file are deleted. The dry run is
especially useful here, because the file doesn't say what it changes:

```
$ cat .csvh/inbox/full-2026-04.csv
sku;name;price;currency
A-100;Nut M8;0.18;CHF
B-200;Bolt M8;0.42;CHF
E-500;Spring washer M8;0.07;CHF
F-600;Lock nut M8;0.25;CHF

$ csvh snapshot --file full-2026-04.csv --label supplier-x --dry
~ sku=A-100  price: 0.17 -> 0.18
+ sku=F-600  currency=CHF, name=Lock nut M8, price=0.25
+1 -0 ~1  (dry run: nothing written)

$ csvh snapshot --file full-2026-04.csv --label supplier-x -m "Supplier X, full list April"
delivered 20260401T060000Z-fe4019-supplier-x to prices: +1 -0 ~1 (commit 92a73cdf7b)
```

A snapshot file must have exactly the table's columns. Its delivery record
keeps only provenance, because the delivered file *is* the resulting table.

## 6. Looking at the history

### log

`csvh log` lists the commits that changed the table, with row counts. It
names each commit's delivery, and marks the table's empty `create`. Every
state of this table came from a delivery, the bolt price correction too:

```
$ csvh log
92a73cdf7b  2026-04-01 08:00  +1 -0 ~1         Supplier X, full list April  (delivery 20260401T060000Z-fe4019-supplier-x)
a58571dfd6  2026-03-16 08:00  +1 -1 ~1         apply week11.csv: +1 -1 ~1  (delivery 20260316T070000Z-b48600-supplier-x)
167bbe9a26  2026-03-12 14:00  +0 -1 ~0         delete discontinued.csv: +0 -1 ~0  (delivery 20260312T130000Z-9815d1-supplier-x)
74847bb412  2026-03-09 08:00  +1 -0 ~1         Supplier X, week 10  (delivery 20260309T070000Z-d1aa05-supplier-x)
2641ce84df  2026-03-03 10:00  +0 -0 ~1         Bolt price correction  (delivery 20260303T090000Z-4cb095-edit)
74a8606803  2026-03-02 09:00  +3 -0 ~0         Track the price list  (delivery 20260302T080000Z-60b8b4-prices)
071fc65d8c  2026-03-02 09:00  +0 -0 ~0         csvh: create table prices  (create)
```

Add `--changes` to see the rows behind the counts:

```
$ csvh log --changes
92a73cdf7b  2026-04-01 08:00  +1 -0 ~1         Supplier X, full list April  (delivery 20260401T060000Z-fe4019-supplier-x)
    ~ sku=A-100  price: 0.17 -> 0.18
    + sku=F-600  currency=CHF, name=Lock nut M8, price=0.25
a58571dfd6  2026-03-16 08:00  +1 -1 ~1         apply week11.csv: +1 -1 ~1  (delivery 20260316T070000Z-b48600-supplier-x)
    ~ sku=A-100  price: 0.16 -> 0.17
    - sku=D-400  currency=CHF, name=Hex key 5mm, price=0.90
    + sku=E-500  currency=CHF, name=Spring washer M8, price=0.07
...
```

### show: the table at any point

`show` prints the table at a revision, or at a date with `--at`. Its default
output is csv. `--format table` aligns the columns for reading in a terminal:

```
$ csvh show --format table
currency  name              price  sku
--------  ----------------  -----  -----
CHF       Nut M8            0.18   A-100
CHF       Bolt M8           0.42   B-200
CHF       Spring washer M8  0.07   E-500
CHF       Lock nut M8       0.25   F-600

$ csvh show --at 2026-03-10 --format table
currency  name         price  sku
--------  -----------  -----  -----
CHF       Nut M8       0.16   A-100
CHF       Bolt M8      0.42   B-200
CHF       Washer M8    0.05   C-300
CHF       Hex key 5mm  0.90   D-400
```

### diff between any two states

`csvh diff` takes git revisions. With no revision it compares HEAD with the
working file, as in section 3:

```
$ csvh diff HEAD~3 HEAD
~ sku=A-100  price: 0.16 -> 0.18
- sku=C-300  currency=CHF, name=Washer M8, price=0.05
- sku=D-400  currency=CHF, name=Hex key 5mm, price=0.90
+ sku=E-500  currency=CHF, name=Spring washer M8, price=0.07
+ sku=F-600  currency=CHF, name=Lock nut M8, price=0.25

$ csvh diff HEAD~3 HEAD --summary
+2 -2 ~1
```

With `--format csv`, the diff is itself a change set with an `_op` column.
`csvh apply` can apply it to another copy of the table:

```
$ csvh diff HEAD~1 HEAD --format csv
currency;name;price;sku;_op
CHF;Nut M8;0.18;A-100;update
CHF;Lock nut M8;0.25;F-600;insert
```

### trace: the story of particular rows

`trace` lists every change to the rows you name. Name one with `--key`;
repeat it for more rows:

```
$ csvh trace --key A-100
92a73cdf7b  2026-04-01 08:00  ~ sku=A-100  price: 0.17 -> 0.18  (delivery 20260401T060000Z-fe4019-supplier-x)
a58571dfd6  2026-03-16 08:00  ~ sku=A-100  price: 0.16 -> 0.17  (delivery 20260316T070000Z-b48600-supplier-x)
74847bb412  2026-03-09 08:00  ~ sku=A-100  price: 0.15 -> 0.16  (delivery 20260309T070000Z-d1aa05-supplier-x)
74a8606803  2026-03-02 09:00  + sku=A-100  currency=CHF, name=Nut M8, price=0.15  (delivery 20260302T080000Z-60b8b4-prices)
```

For a composite key, give the values in key order like a csv line:
`--key 'ZH;A-100'`. For many rows, put the keys in a csv with the key
columns, keep it in the inbox (a file anywhere else in the work tree would
trigger csvh's warning that it "may get committed"), and pass
`--file keys.csv`, or pipe it with `--file -`.

### timeline: the whole history as one table

`timeline` turns the history into one table of **row versions**. Each version
has the time span it was valid for, the commits that started and ended it, and
the delivery that created it. Here it is cut down to a few columns (the full
output also has `currency`, `_from_commit` and `_to_commit`):

```
$ csvh timeline | cut -d';' -f2-6,9
name;price;sku;_valid_from;_valid_to;_delivery
Nut M8;0.15;A-100;2026-03-02T09:00:00+01:00;2026-03-09T08:00:00+01:00;20260302T080000Z-60b8b4-prices
Nut M8;0.16;A-100;2026-03-09T08:00:00+01:00;2026-03-16T08:00:00+01:00;20260309T070000Z-d1aa05-supplier-x
Nut M8;0.17;A-100;2026-03-16T08:00:00+01:00;2026-04-01T08:00:00+02:00;20260316T070000Z-b48600-supplier-x
Nut M8;0.18;A-100;2026-04-01T08:00:00+02:00;;20260401T060000Z-fe4019-supplier-x
Bolt M8;0.40;B-200;2026-03-02T09:00:00+01:00;2026-03-03T10:00:00+01:00;20260302T080000Z-60b8b4-prices
Bolt M8;0.42;B-200;2026-03-03T10:00:00+01:00;;20260303T090000Z-4cb095-edit
Washer M8;0.05;C-300;2026-03-02T09:00:00+01:00;2026-03-12T14:00:00+01:00;20260302T080000Z-60b8b4-prices
Hex key 5mm;0.90;D-400;2026-03-09T08:00:00+01:00;2026-03-16T08:00:00+01:00;20260309T070000Z-d1aa05-supplier-x
Spring washer M8;0.07;E-500;2026-03-16T08:00:00+01:00;;20260316T070000Z-b48600-supplier-x
Lock nut M8;0.25;F-600;2026-04-01T08:00:00+02:00;;20260401T060000Z-fe4019-supplier-x
```

An empty `_valid_to` means the version is still current. `_delivery` names
the delivery that made the version; the bolt price correction shows up as
the patch `…-edit`. (It would be empty for a hand edit, a plain `git commit`
that got past the hook with `--no-verify`.) This table is a good starting point
for a spreadsheet, pandas or SQL, for example "what was the price of A-100 on
March 20?".

### Writing views to files

Every view prints to stdout. `-o NAME` with a bare name writes to
`.csvh/out/NAME` instead. Git ignores that folder too:

```
$ csvh timeline -o timeline.csv
$ ls .csvh/out
timeline.csv
```

## 7. Delivery records

`csvh delivery show <id>` rebuilds a delivered file from its record. A unique
prefix of the name is enough:

```
$ csvh delivery show 20260309
currency;name;price;sku
CHF;Nut M8;0.16;A-100
CHF;Hex key 5mm;0.90;D-400

$ csvh delivery show 20260316
currency;name;price;sku;_op
CHF;Nut M8;0.17;A-100;update
;;;D-400;delete
CHF;Spring washer M8;0.07;E-500;insert
```

A patch keeps no values in its record. `delivery show` gives what it changed
against the commit before it, as a change set:

```
$ csvh delivery show 20260303
currency;name;price;sku;_op
CHF;Bolt M8;0.42;B-200;update
```

For the supplier's files, this is the *delivered* change set: what the supplier sent, in canonical
order. It can differ from the *effective* change set, meaning what actually
changed in the table. A row that is delivered with the values it already has
is part of the delivery but doesn't change anything. The April snapshot is an
example: it delivered four rows, but `log` shows only two changes.

```
$ csvh delivery show 20260401 --format table
currency  name              price  sku
--------  ----------------  -----  -----
CHF       Nut M8            0.18   A-100
CHF       Bolt M8           0.42   B-200
CHF       Spring washer M8  0.07   E-500
CHF       Lock nut M8       0.25   F-600
```

If you need the original bytes as well, create the table with
`--keep-originals`. csvh then also commits each delivered file under
`.csvh/originals/`.

## 8. Checking the history

`csvh check` verifies the committed history. Every table must be canonical,
with the recorded columns and unique keys. Every delivery record must match
its commit: replaying the delivery on the parent commit must give exactly the
committed table.

```
$ csvh check
ok
```

The pre-commit and pre-push hooks that `csvh install` set up run the same
checks on what you commit and push. Commits that changed rows without a
delivery record (hand edits made with `git commit --no-verify`) are listed
as warnings: the history is still valid, `check` still says `ok`. Run `csvh check` in CI as well. CI also
catches clones that never ran `csvh install` (see example 2).

---

## Cheat sheet

| Task | Command |
|---|---|
| once per clone | `csvh install` |
| new table | `csvh create FILE --key COLS --like F` (or `--columns C,…`), then `csvh snapshot --file F` |
| is the working file changed? | `csvh status`, `csvh diff` |
| commit an edit | `csvh commit [-m MSG]` (`--dry` first; several tables: `-t T`, `--all` or `csvh group-commit`) |
| try a delivery | `csvh upsert\|update\|insert\|delete\|apply\|snapshot --file F --dry` |
| deliver | same, without `--dry`; add `--label SOURCE`, `-m MSG` |
| history | `csvh log [--changes]` |
| the table back then | `csvh show REV`, `csvh show --at DATE` |
| what changed between two states | `csvh diff A B [--summary] [--format csv]` |
| history of some rows | `csvh trace --key ID` or `--file KEYS.csv` |
| history as data | `csvh timeline [-o FILE]` |
| what did a delivery contain? | `csvh delivery show ID` |
| is the history sound? | `csvh check` |

Next: [example 2](example-2.md) covers branches, merges, conflicts, comparing
histories, new clones and standalone mode.
