# Example 3: a history from dated extracts

[Example 1](example-1.md) and [Example 2](example-2.md) recorded changes as
they happened. Often the history already exists somewhere else: a system
exports the full price list every month, and the extracts are kept as files
with known dates. csvh can turn them into a history, and correct it later.

You will see:

- building a table's history from dated extracts with `csvh create` and
  `csvh backfill`,
- what the dates change in `log`, `show --at`, `trace` and `timeline`,
- an extract that turns up late, inserted into the past with
  `backfill --clone`,
- comparing the original and the rebuilt history,
- re-dating and dropping deliveries with `history export` and
  `history rebuild`,
- a rebuild that fails, and why.

All output is real csvh output. The design behind it is in section 5c of
[the plan](plan.md).

The repository already holds other work: one commit, `Purchasing
repository`, made today (2026-12-16). The extracts lie in the inbox, which
git ignores:

```
.csvh/inbox/erp/2026-01.csv
.csvh/inbox/erp/2026-02.csv
.csvh/inbox/erp/2026-03.csv
.csvh/inbox/erp/2026-04.csv
```

The January extract:

```
sku;name;price;currency
A-100;Nut M8;0.15;CHF
B-200;Bolt M8;0.40;CHF
C-300;Washer M8;0.05;CHF
```

---

## 1. Build the history

First define the table. `csvh create` takes its file, key and columns, here
the columns of the January extract; it ignores the extract's rows. It
commits an empty table:

```
$ csvh create data/prices.csv --key sku --like .csvh/inbox/erp/2026-01.csv
created table prices (data/prices.csv, columns: currency, name, price, sku; key: sku); fill it with a delivery, e.g. 'csvh snapshot -t prices --file FILE'

$ cat data/prices.csv
currency;name;price;sku
```

All rows arrive by deliveries, the first ones included. The extracts are
listed in a **manifest**: a csv with the columns `date` and `file`, and
optionally `table`, `label` and `encoding`. Files are relative to the
manifest. The order of the rows doesn't matter; the dates do:

```
$ cat .csvh/inbox/erp/history.csv
date;file;label
2026-04-30;2026-04.csv;erp
2026-02-28;2026-02.csv;erp
2026-01-31;2026-01.csv;erp
2026-03-31;2026-03.csv;erp
```

`--dry` checks every file and shows what each extract would change, compared
with the one before it:

```
$ csvh backfill --manifest erp/history.csv --dry
2026-01-31T00:00:00Z  prices  2026-01.csv  +3 -0 ~0  20260131T000000Z-f6ea49-erp
2026-02-28T00:00:00Z  prices  2026-02.csv  +1 -0 ~1  20260228T000000Z-dd1b03-erp
2026-03-31T00:00:00Z  prices  2026-03.csv  +0 -1 ~1  20260331T000000Z-322d8e-erp
2026-04-30T00:00:00Z  prices  2026-04.csv  +1 -0 ~2  20260430T000000Z-de1cd0-erp
4 to deliver, 0 already applied (dry run: nothing written)
```

Each extract becomes a snapshot delivery, one dated commit each, oldest
first. A snapshot replaces the whole table, so a row missing from an extract
is deleted (`-1` in March: `C-300` was discontinued):

```
$ csvh backfill --manifest erp/history.csv
2026-01-31T00:00:00Z  prices  2026-01.csv  +3 -0 ~0  20260131T000000Z-f6ea49-erp (commit 9afad0b719)
2026-02-28T00:00:00Z  prices  2026-02.csv  +1 -0 ~1  20260228T000000Z-dd1b03-erp (commit 54ace9dbc7)
2026-03-31T00:00:00Z  prices  2026-03.csv  +0 -1 ~1  20260331T000000Z-322d8e-erp (commit 628bd77ce0)
2026-04-30T00:00:00Z  prices  2026-04.csv  +1 -0 ~2  20260430T000000Z-de1cd0-erp (commit 7e3fee44ad)
4 delivered, 0 already applied
```

The table's commits sit on top of today's `Purchasing repository` and the
`create`, but carry the dates of the extracts. Dates only have to increase
along the commits of the table itself; unrelated commits don't count, and
neither do commits in which the table has no rows, like its `create`:

```
$ git log --format='%h %cs %s'
7e3fee4 2026-04-30 snapshot 2026-04.csv: +1 -0 ~2
628bd77 2026-03-31 snapshot 2026-03.csv: +0 -1 ~1
54ace9d 2026-02-28 snapshot 2026-02.csv: +1 -0 ~1
9afad0b 2026-01-31 snapshot 2026-01.csv: +3 -0 ~0
d00d3d8 2026-12-16 csvh: create table prices
a04d77a 2026-12-16 Purchasing repository
```

Each delivery record is named after its date and keeps it as `as_of`. Its
`delivered_at` stays the real time of the import, so the record tells both
when the data is from and when it arrived.

## 2. The views use the dates

```
$ csvh log
7e3fee44ad  2026-04-30 00:00  +1 -0 ~2         snapshot 2026-04.csv: +1 -0 ~2  (delivery 20260430T000000Z-de1cd0-erp)
628bd77ce0  2026-03-31 00:00  +0 -1 ~1         snapshot 2026-03.csv: +0 -1 ~1  (delivery 20260331T000000Z-322d8e-erp)
54ace9dbc7  2026-02-28 00:00  +1 -0 ~1         snapshot 2026-02.csv: +1 -0 ~1  (delivery 20260228T000000Z-dd1b03-erp)
9afad0b719  2026-01-31 00:00  +3 -0 ~0         snapshot 2026-01.csv: +3 -0 ~0  (delivery 20260131T000000Z-f6ea49-erp)
d00d3d8f4b  2026-12-16 19:41  +0 -0 ~0         csvh: create table prices  (create)
```

The price list as it was in mid-March:

```
$ csvh show --at 2026-03-15 --format table
currency  name             price  sku
--------  ---------------  -----  -----
CHF       Nut M8           0.16   A-100
CHF       Bolt M8          0.40   B-200
CHF       Washer M8        0.05   C-300
CHF       Threaded rod M8  2.10   D-400
```

`--at` looks at the table's own commits. A commit of unrelated work with
another date doesn't move the answer. Before the first extract, the table
doesn't exist yet:

```
$ csvh show --at 2026-01-15
csvh: error: table prices does not exist at 2026-01-15
```

The history of one product:

```
$ csvh trace --key B-200
9afad0b719  2026-01-31 00:00  + sku=B-200  currency=CHF, name=Bolt M8, price=0.40  (delivery 20260131T000000Z-f6ea49-erp)
628bd77ce0  2026-03-31 00:00  ~ sku=B-200  price: 0.40 -> 0.42  (delivery 20260331T000000Z-322d8e-erp)
```

## 3. Everyday work goes on

From May on, the table is also maintained directly. Supplier X sends a price
change, delivered with the date of its letter:

```
$ cat .csvh/inbox/supplier.csv
sku;price
B-200;0.45

$ csvh update --file supplier.csv --label supplier-x --date 2026-05-12
delivered 20260512T000000Z-446047-supplier-x to prices: +0 -0 ~1 (commit 64c244b281)
```

Today, Ana corrects a product name by hand and commits it, dated today as
usual:

```
$ csvh diff
~ sku=E-500  name: Spring washer M8 -> Spring lock washer M8

$ git commit -qam 'Correct name of E-500'

$ csvh log
1dae34b0b3  2026-12-16 11:58  +0 -0 ~1         Correct name of E-500  (edit)
64c244b281  2026-05-12 00:00  +0 -0 ~1         update supplier.csv: +0 -0 ~1  (delivery 20260512T000000Z-446047-supplier-x)
7e3fee44ad  2026-04-30 00:00  +1 -0 ~2         snapshot 2026-04.csv: +1 -0 ~2  (delivery 20260430T000000Z-de1cd0-erp)
628bd77ce0  2026-03-31 00:00  +0 -1 ~1         snapshot 2026-03.csv: +0 -1 ~1  (delivery 20260331T000000Z-322d8e-erp)
54ace9dbc7  2026-02-28 00:00  +1 -0 ~1         snapshot 2026-02.csv: +1 -0 ~1  (delivery 20260228T000000Z-dd1b03-erp)
9afad0b719  2026-01-31 00:00  +3 -0 ~0         snapshot 2026-01.csv: +3 -0 ~0  (delivery 20260131T000000Z-f6ea49-erp)
d00d3d8f4b  2026-12-16 19:41  +0 -0 ~0         csvh: create table prices  (create)
```

The table's last commit is now dated today. From here on, an extract with an
older date can't simply be appended any more.

## 4. Extracts that turn up late

Two more extracts are found: the one from the end of May, and an extra one
from mid-March. They are added to the manifest:

```
$ cat .csvh/inbox/erp/history.csv
date;file;label
2026-04-30;2026-04.csv;erp
2026-02-28;2026-02.csv;erp
2026-01-31;2026-01.csv;erp
2026-03-31;2026-03.csv;erp
2026-05-31;2026-05.csv;erp
2026-03-15;2026-03-15.csv;erp
```

Both lie before the table's last commit. Putting them in their place changes
every commit after them, so their ids change too. csvh never does that to
the repository you work in:

```
$ csvh backfill --manifest erp/history.csv
csvh: error: erp/history.csv line 7: 2026-03-15T00:00:00Z lies before the last commit of table prices; inserting into the past rewrites the history, so pass --clone DIR to build the result in a new clone
```

With `--clone`, csvh builds the rewritten history in a **new clone**. The
entries delivered before are recognized by date and content and skipped:

```
$ csvh backfill --manifest erp/history.csv --clone ../prices-rebuilt --dry
2026-01-31T00:00:00Z  prices  2026-01.csv  already applied (20260131T000000Z-f6ea49-erp)
2026-02-28T00:00:00Z  prices  2026-02.csv  already applied (20260228T000000Z-dd1b03-erp)
2026-03-31T00:00:00Z  prices  2026-03.csv  already applied (20260331T000000Z-322d8e-erp)
2026-04-30T00:00:00Z  prices  2026-04.csv  already applied (20260430T000000Z-de1cd0-erp)
2026-03-15T00:00:00Z  prices  2026-03-15.csv  new  +0 -0 ~1
2026-05-31T00:00:00Z  prices  2026-05.csv  new  +0 -0 ~1
rebuilt from 628bd77ce0 on: 4 commit(s) rewritten (dry run: nothing written)
2 to deliver into the clone, 4 already applied

$ csvh backfill --manifest erp/history.csv --clone ../prices-rebuilt
2026-01-31T00:00:00Z  prices  2026-01.csv  already applied (20260131T000000Z-f6ea49-erp)
2026-02-28T00:00:00Z  prices  2026-02.csv  already applied (20260228T000000Z-dd1b03-erp)
2026-03-31T00:00:00Z  prices  2026-03.csv  already applied (20260331T000000Z-322d8e-erp)
2026-04-30T00:00:00Z  prices  2026-04.csv  already applied (20260430T000000Z-de1cd0-erp)
2026-03-15T00:00:00Z  prices  2026-03-15.csv  new  +0 -0 ~1  (commit 14c2cc91da)
2026-05-31T00:00:00Z  prices  2026-05.csv  new  +0 -0 ~1  (commit a62f409171)
rebuilt from 628bd77ce0 on: 4 commit(s) rewritten; the result is in ../prices-rebuilt
2 delivered into the clone, 4 already applied
```

The repository itself hasn't changed:

```
$ git log --oneline -1
1dae34b Correct name of E-500
```

In the clone, each new extract sits directly before the table's next commit.
Everything before the first one (`Purchasing repository`, `create`, January,
February)
keeps its id; everything after it was **replayed** on the new state:

```
$ cd ../prices-rebuilt
$ git log --format='%h %cs %s'
18f1782 2026-12-16 Correct name of E-500
a62f409 2026-05-31 snapshot 2026-05.csv: +0 -0 ~1
a737680 2026-05-12 update supplier.csv: +0 -0 ~1
42a12a8 2026-04-30 snapshot 2026-04.csv: +1 -0 ~2
23ee63a 2026-03-31 snapshot 2026-03.csv: +0 -1 ~1
14c2cc9 2026-03-15 snapshot 2026-03-15.csv: +0 -0 ~1
54ace9d 2026-02-28 snapshot 2026-02.csv: +1 -0 ~1
9afad0b 2026-01-31 snapshot 2026-01.csv: +3 -0 ~0
d00d3d8 2026-12-16 csvh: create table prices
a04d77a 2026-12-16 Purchasing repository
```

How each kind of commit is replayed:

- A **snapshot** is its own rows, whatever came before.
- A **change-set delivery** (the supplier's `update`) is applied again, with
  its command and the same strict checks as the first time.
- A **hand edit** carries over only the cells it changed.

The hand edit renamed `E-500`. The May extract, now before it, already has
the new name, so the edit no longer changes anything. Its commit stays, but
`csvh log` lists only commits that changed the table:

```
$ csvh log
a62f409171  2026-05-31 00:00  +0 -0 ~1         snapshot 2026-05.csv: +0 -0 ~1  (delivery 20260531T000000Z-85dcf7-erp)
a737680b04  2026-05-12 00:00  +0 -0 ~1         update supplier.csv: +0 -0 ~1  (delivery 20260512T000000Z-446047-supplier-x)
42a12a801c  2026-04-30 00:00  +1 -0 ~2         snapshot 2026-04.csv: +1 -0 ~2  (delivery 20260430T000000Z-de1cd0-erp)
23ee63af09  2026-03-31 00:00  +0 -1 ~1         snapshot 2026-03.csv: +0 -1 ~1  (delivery 20260331T000000Z-322d8e-erp)
14c2cc91da  2026-03-15 00:00  +0 -0 ~1         snapshot 2026-03-15.csv: +0 -0 ~1  (delivery 20260315T000000Z-e14230-erp)
54ace9dbc7  2026-02-28 00:00  +1 -0 ~1         snapshot 2026-02.csv: +1 -0 ~1  (delivery 20260228T000000Z-dd1b03-erp)
9afad0b719  2026-01-31 00:00  +3 -0 ~0         snapshot 2026-01.csv: +3 -0 ~0  (delivery 20260131T000000Z-f6ea49-erp)
d00d3d8f4b  2026-12-16 19:41  +0 -0 ~0         csvh: create table prices  (create)
```

Commit messages stay as they were. Their counts describe the original
commit; `csvh log` computes the counts in its third column itself.

The views now see the mid-March prices:

```
$ csvh show --at 2026-03-20 --format table
currency  name             price  sku
--------  ---------------  -----  -----
CHF       Nut M8           0.16   A-100
CHF       Bolt M8          0.41   B-200
CHF       Washer M8        0.05   C-300
CHF       Threaded rod M8  2.10   D-400

$ csvh trace --key B-200
9afad0b719  2026-01-31 00:00  + sku=B-200  currency=CHF, name=Bolt M8, price=0.40  (delivery 20260131T000000Z-f6ea49-erp)
14c2cc91da  2026-03-15 00:00  ~ sku=B-200  price: 0.40 -> 0.41  (delivery 20260315T000000Z-e14230-erp)
23ee63af09  2026-03-31 00:00  ~ sku=B-200  price: 0.41 -> 0.42  (delivery 20260331T000000Z-322d8e-erp)
a737680b04  2026-05-12 00:00  ~ sku=B-200  price: 0.42 -> 0.45  (delivery 20260512T000000Z-446047-supplier-x)

$ csvh timeline | cut -d';' -f1-6
currency;name;price;sku;_valid_from;_valid_to
CHF;Nut M8;0.15;A-100;2026-01-31T00:00:00Z;2026-02-28T00:00:00Z
CHF;Nut M8;0.16;A-100;2026-02-28T00:00:00Z;2026-04-30T00:00:00Z
CHF;Nut M8;0.17;A-100;2026-04-30T00:00:00Z;
CHF;Bolt M8;0.40;B-200;2026-01-31T00:00:00Z;2026-03-15T00:00:00Z
CHF;Bolt M8;0.41;B-200;2026-03-15T00:00:00Z;2026-03-31T00:00:00Z
CHF;Bolt M8;0.42;B-200;2026-03-31T00:00:00Z;2026-05-12T00:00:00Z
CHF;Bolt M8;0.45;B-200;2026-05-12T00:00:00Z;
CHF;Washer M8;0.05;C-300;2026-01-31T00:00:00Z;2026-03-31T00:00:00Z
CHF;Threaded rod M8;2.10;D-400;2026-02-28T00:00:00Z;2026-04-30T00:00:00Z
CHF;Threaded rod M8;2.25;D-400;2026-04-30T00:00:00Z;
CHF;Spring washer M8;0.07;E-500;2026-04-30T00:00:00Z;2026-05-31T00:00:00Z
CHF;Spring lock washer M8;0.07;E-500;2026-05-31T00:00:00Z;

$ csvh check
ok
```

The clone is ready to use: it has its own `.csvh/inbox/`, and `csvh install`
already ran in it.

## 5. Compare the two histories

Fetch the clone's branch into the original repository and compare by
content:

```
$ git fetch -q ../prices-rebuilt main:refs/remotes/rebuilt/main
$ csvh compare main rebuilt/main
prices: main has 7 state(s), rebuilt/main has 8
common history: 3 state(s), last: 54ace9dbc7 snapshot 2026-02.csv: +1 -0 ~1
diverged: 4 later state(s) in main, 5 in rebuilt/main
same content reached on both sides after diverging:
  main 628bd77ce0 snapshot 2026-03.csv: +0 -1 ~1  ==  rebuilt/main 23ee63af09 snapshot 2026-03.csv: +0 -1 ~1
  main 7e3fee44ad snapshot 2026-04.csv: +1 -0 ~2  ==  rebuilt/main 42a12a801c snapshot 2026-04.csv: +1 -0 ~2
  main 64c244b281 update supplier.csv: +0 -0 ~1  ==  rebuilt/main a737680b04 update supplier.csv: +0 -0 ~1
  main 1dae34b0b3 Correct name of E-500  ==  rebuilt/main a62f409171 snapshot 2026-05.csv: +0 -0 ~1
the final states are identical
```

Only the history between February and today differs. Where it ends, both
sides agree.

**Adopting the clone.** If the rebuilt history is the one to keep, it
replaces the old one: push it from the clone with `git push --force`, or
reset the original branch to `rebuilt/main`. Every commit from the first
change on has a new id, unrelated ones included, so everyone else who has
the branch must reset onto the new history. If late extracts are frequent,
keep the table in a repository of its own (a standalone csvh repository
works too), so that only its own history is ever rewritten.

## 6. Correct the history: export, edit, rebuild

Two things turn out to be wrong in the clone:

- The April extract was made on April 28, not April 30.
- The mid-March extract was a test export and shouldn't be in the history.

`csvh history export` writes the history as a **plan**: one row per commit
that changed the table. Deliveries appear as `delivery:<id>`, other commits
that changed rows (hand edits, merges) as `commit:<sha>`. The empty `create`
isn't listed, and the hand edit changes nothing any more in the clone, so
every row here is a delivery:

```
$ csvh history export
date;table;source;label
2026-01-31T00:00:00Z;prices;delivery:20260131T000000Z-f6ea49-erp;erp
2026-02-28T00:00:00Z;prices;delivery:20260228T000000Z-dd1b03-erp;erp
2026-03-15T00:00:00Z;prices;delivery:20260315T000000Z-e14230-erp;erp
2026-03-31T00:00:00Z;prices;delivery:20260331T000000Z-322d8e-erp;erp
2026-04-30T00:00:00Z;prices;delivery:20260430T000000Z-de1cd0-erp;erp
2026-05-12T00:00:00Z;prices;delivery:20260512T000000Z-446047-supplier-x;supplier-x
2026-05-31T00:00:00Z;prices;delivery:20260531T000000Z-85dcf7-erp;erp
```

Save it, change the April date, and delete the mid-March row:

```
$ csvh history export > .csvh/inbox/plan.csv
$ # edit .csvh/inbox/plan.csv
$ cat .csvh/inbox/plan.csv
date;table;source;label
2026-01-31T00:00:00Z;prices;delivery:20260131T000000Z-f6ea49-erp;erp
2026-02-28T00:00:00Z;prices;delivery:20260228T000000Z-dd1b03-erp;erp
2026-03-31T00:00:00Z;prices;delivery:20260331T000000Z-322d8e-erp;erp
2026-04-28;prices;delivery:20260430T000000Z-de1cd0-erp;erp
2026-05-12T00:00:00Z;prices;delivery:20260512T000000Z-446047-supplier-x;supplier-x
2026-05-31T00:00:00Z;prices;delivery:20260531T000000Z-85dcf7-erp;erp
```

In a plan you can:

- change a delivery's date (re-date it, or move it between others),
- delete a delivery's row (drop it),
- add a row with a snapshot file as its source.

`commit:` rows must stay, with their dates, because such commits may also
hold other work.

`history rebuild` builds the plan into another new clone:

```
$ csvh history rebuild --plan plan.csv --clone ../prices-fixed --dry
2026-03-15T00:00:00Z  prices  delivery:20260315T000000Z-e14230-erp  dropped
2026-04-28T00:00:00Z  prices  delivery:20260428T000000Z-de1cd0-erp  redated  +1 -0 ~2
rebuilt from 14c2cc91da on: 5 commit(s) rewritten (dry run: nothing written)

$ csvh history rebuild --plan plan.csv --clone ../prices-fixed
2026-03-15T00:00:00Z  prices  delivery:20260315T000000Z-e14230-erp  dropped
2026-04-28T00:00:00Z  prices  delivery:20260428T000000Z-de1cd0-erp  redated  +1 -0 ~2  (commit b3b9ecba46)
rebuilt from 14c2cc91da on: 5 commit(s) rewritten; the result is in ../prices-fixed
```

The re-dated delivery's record is renamed after its new date, and the
dropped one's record is gone:

```
$ cd ../prices-fixed
$ csvh log
fd7b3cb914  2026-05-31 00:00  +0 -0 ~1         snapshot 2026-05.csv: +0 -0 ~1  (delivery 20260531T000000Z-85dcf7-erp)
c8d51c61c7  2026-05-12 00:00  +0 -0 ~1         update supplier.csv: +0 -0 ~1  (delivery 20260512T000000Z-446047-supplier-x)
b3b9ecba46  2026-04-28 00:00  +1 -0 ~2         snapshot 2026-04.csv: +1 -0 ~2  (delivery 20260428T000000Z-de1cd0-erp)
628bd77ce0  2026-03-31 00:00  +0 -1 ~1         snapshot 2026-03.csv: +0 -1 ~1  (delivery 20260331T000000Z-322d8e-erp)
54ace9dbc7  2026-02-28 00:00  +1 -0 ~1         snapshot 2026-02.csv: +1 -0 ~1  (delivery 20260228T000000Z-dd1b03-erp)
9afad0b719  2026-01-31 00:00  +3 -0 ~0         snapshot 2026-01.csv: +3 -0 ~0  (delivery 20260131T000000Z-f6ea49-erp)
d00d3d8f4b  2026-12-16 19:41  +0 -0 ~0         csvh: create table prices  (create)

$ ls .csvh/deliveries/prices
20260131T000000Z-f6ea49-erp.json
20260228T000000Z-dd1b03-erp.json
20260331T000000Z-322d8e-erp.json
20260428T000000Z-de1cd0-erp.json
20260512T000000Z-446047-supplier-x.json
20260512T000000Z-446047-supplier-x.keys.csv
20260531T000000Z-85dcf7-erp.json

$ csvh check
ok
```

Without the mid-March extract, the March commit `628bd77ce0` is the same
commit as in the original repository again: same parent, same content, same
id.

An unchanged plan rebuilds the identical history, so exporting and
rebuilding is always safe to try. `--dry` shows the effect first.

## 7. When a replay fails

Back in the original repository, one more extract shows up, dated May 20.
It calls `E-500` "Spring washer M8 DIN 127":

```
$ cat .csvh/inbox/erp/more.csv
date;file;label
2026-05-20;2026-05-20.csv;erp

$ csvh backfill --manifest erp/more.csv --clone ../prices-may --dry
csvh: error: cannot rebuild: commit:1dae34b0b354a4123507b1bf4e84c48ef3f83aa7 at 1dae34b0b3 (Correct name of E-500): cell conflict at key (sku=E-500), column name: the new base has 'Spring washer M8 DIN 127', the commit 'Spring lock washer M8'
```

The hand edit changed `E-500`'s name from "Spring washer M8". On top of the
May 20 extract, the name it started from is no longer there, and csvh won't
guess which name is right. Nothing is written; without `--dry`, the clone
folder would be removed again. Strict change-set deliveries fail the same
way, e.g. an `insert` of a key that an inserted snapshot already has.

To go on, decide on the name first: fix the extract file, or rebuild
without it.
