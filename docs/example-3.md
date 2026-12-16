# Example 3: a history from dated extracts

[Example 1](example-1.md) and [Example 2](example-2.md) recorded changes as
they happened. Often the history already exists somewhere else: a system
exports the full price list every month, and the extracts are kept as files
with known dates. csvh can turn them into a history, and correct it later.

You will see:

- building a table's history from dated extracts with `add --date` and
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

The first extract creates the table. `--date` dates the commit with the day
the extract was made, not with today:

```
$ cp .csvh/inbox/erp/2026-01.csv data/prices.csv
$ csvh add data/prices.csv --key sku --date 2026-01-31
added table prices (data/prices.csv, 3 rows, key: sku)
```

The other extracts are listed in a **manifest**: a csv with the columns
`date` and `file`, and optionally `table`, `label` and `encoding`. Files are
relative to the manifest. The order of the rows doesn't matter; the dates do:

```
$ cat .csvh/inbox/erp/history.csv
date;file;label
2026-04-30;2026-04.csv;erp
2026-02-28;2026-02.csv;erp
2026-03-31;2026-03.csv;erp
```

`--dry` checks every file and shows what each extract would change, compared
with the one before it:

```
$ csvh backfill --manifest erp/history.csv --dry
2026-02-28T00:00:00Z  prices  2026-02.csv  +1 -0 ~1  20260228T000000Z-dd1b03-erp
2026-03-31T00:00:00Z  prices  2026-03.csv  +0 -1 ~1  20260331T000000Z-322d8e-erp
2026-04-30T00:00:00Z  prices  2026-04.csv  +1 -0 ~2  20260430T000000Z-de1cd0-erp
3 to deliver, 0 already applied (dry run: nothing written)
```

Each extract becomes a snapshot delivery, one dated commit each, oldest
first. A snapshot replaces the whole table, so a row missing from an extract
is deleted (`-1` in March: `C-300` was discontinued):

```
$ csvh backfill --manifest erp/history.csv
2026-02-28T00:00:00Z  prices  2026-02.csv  +1 -0 ~1  20260228T000000Z-dd1b03-erp (commit b2cef8dfbf)
2026-03-31T00:00:00Z  prices  2026-03.csv  +0 -1 ~1  20260331T000000Z-322d8e-erp (commit 96e5fb22f4)
2026-04-30T00:00:00Z  prices  2026-04.csv  +1 -0 ~2  20260430T000000Z-de1cd0-erp (commit c278320368)
3 delivered, 0 already applied
```

The table's commits sit on top of today's `Purchasing repository`, but carry
the dates of the extracts. Dates only have to increase along the commits of
the table itself; unrelated commits don't count:

```
$ git log --format='%h %cs %s'
c278320 2026-04-30 snapshot 2026-04.csv: +1 -0 ~2
96e5fb2 2026-03-31 snapshot 2026-03.csv: +0 -1 ~1
b2cef8d 2026-02-28 snapshot 2026-02.csv: +1 -0 ~1
fb5519f 2026-01-31 csvh: add table prices
132fd63 2026-12-16 Purchasing repository
```

Each delivery record is named after its date and keeps it as `as_of`. Its
`delivered_at` stays the real time of the import, so the record tells both
when the data is from and when it arrived.

## 2. The views use the dates

```
$ csvh log
c278320368  2026-04-30 00:00  +1 -0 ~2         snapshot 2026-04.csv: +1 -0 ~2  (delivery 20260430T000000Z-de1cd0-erp)
96e5fb22f4  2026-03-31 00:00  +0 -1 ~1         snapshot 2026-03.csv: +0 -1 ~1  (delivery 20260331T000000Z-322d8e-erp)
b2cef8dfbf  2026-02-28 00:00  +1 -0 ~1         snapshot 2026-02.csv: +1 -0 ~1  (delivery 20260228T000000Z-dd1b03-erp)
fb5519fcb6  2026-01-31 00:00  +3 -0 ~0         csvh: add table prices  (edit)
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
another date doesn't move the answer.

The history of one product:

```
$ csvh trace --key B-200
fb5519fcb6  2026-01-31 00:00  + sku=B-200  currency=CHF, name=Bolt M8, price=0.40
96e5fb22f4  2026-03-31 00:00  ~ sku=B-200  price: 0.40 -> 0.42  (delivery 20260331T000000Z-322d8e-erp)
```

## 3. Everyday work goes on

From May on, the table is also maintained directly. Supplier X sends a price
change, delivered with the date of its letter:

```
$ cat .csvh/inbox/supplier.csv
sku;price
B-200;0.45

$ csvh update --file supplier.csv --label supplier-x --date 2026-05-12
delivered 20260512T000000Z-446047-supplier-x to prices: +0 -0 ~1 (commit 6b2a129003)
```

Today, Ana corrects a product name by hand and commits it, dated today as
usual:

```
$ csvh diff
~ sku=E-500  name: Spring washer M8 -> Spring lock washer M8

$ git commit -qam 'Correct name of E-500'

$ csvh log
311f1d8a90  2026-12-16 11:58  +0 -0 ~1         Correct name of E-500  (edit)
6b2a129003  2026-05-12 00:00  +0 -0 ~1         update supplier.csv: +0 -0 ~1  (delivery 20260512T000000Z-446047-supplier-x)
c278320368  2026-04-30 00:00  +1 -0 ~2         snapshot 2026-04.csv: +1 -0 ~2  (delivery 20260430T000000Z-de1cd0-erp)
96e5fb22f4  2026-03-31 00:00  +0 -1 ~1         snapshot 2026-03.csv: +0 -1 ~1  (delivery 20260331T000000Z-322d8e-erp)
b2cef8dfbf  2026-02-28 00:00  +1 -0 ~1         snapshot 2026-02.csv: +1 -0 ~1  (delivery 20260228T000000Z-dd1b03-erp)
fb5519fcb6  2026-01-31 00:00  +3 -0 ~0         csvh: add table prices  (edit)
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
2026-03-31;2026-03.csv;erp
2026-05-31;2026-05.csv;erp
2026-03-15;2026-03-15.csv;erp
```

Both lie before the table's last commit. Putting them in their place changes
every commit after them, so their ids change too. csvh never does that to
the repository you work in:

```
$ csvh backfill --manifest erp/history.csv
csvh: error: erp/history.csv line 6: 2026-03-15T00:00:00Z lies before the last commit of table prices; inserting into the past rewrites the history, so pass --clone DIR to build the result in a new clone
```

With `--clone`, csvh builds the rewritten history in a **new clone**. The
entries delivered before are recognized by date and content and skipped:

```
$ csvh backfill --manifest erp/history.csv --clone ../prices-rebuilt --dry
2026-02-28T00:00:00Z  prices  2026-02.csv  already applied (20260228T000000Z-dd1b03-erp)
2026-03-31T00:00:00Z  prices  2026-03.csv  already applied (20260331T000000Z-322d8e-erp)
2026-04-30T00:00:00Z  prices  2026-04.csv  already applied (20260430T000000Z-de1cd0-erp)
2026-03-15T00:00:00Z  prices  2026-03-15.csv  new  +0 -0 ~1
2026-05-31T00:00:00Z  prices  2026-05.csv  new  +0 -0 ~1
rebuilt from 96e5fb22f4 on: 4 commit(s) rewritten (dry run: nothing written)
2 to deliver into the clone, 3 already applied

$ csvh backfill --manifest erp/history.csv --clone ../prices-rebuilt
2026-02-28T00:00:00Z  prices  2026-02.csv  already applied (20260228T000000Z-dd1b03-erp)
2026-03-31T00:00:00Z  prices  2026-03.csv  already applied (20260331T000000Z-322d8e-erp)
2026-04-30T00:00:00Z  prices  2026-04.csv  already applied (20260430T000000Z-de1cd0-erp)
2026-03-15T00:00:00Z  prices  2026-03-15.csv  new  +0 -0 ~1  (commit eeecd6ee7a)
2026-05-31T00:00:00Z  prices  2026-05.csv  new  +0 -0 ~1  (commit 7df1d3b190)
rebuilt from 96e5fb22f4 on: 4 commit(s) rewritten; the result is in ../prices-rebuilt
2 delivered into the clone, 3 already applied
```

The repository itself hasn't changed:

```
$ git log --oneline -1
311f1d8 Correct name of E-500
```

In the clone, each new extract sits directly before the table's next commit.
Everything before the first one (`Purchasing repository`, `add`, February)
keeps its id; everything after it was **replayed** on the new state:

```
$ cd ../prices-rebuilt
$ git log --format='%h %cs %s'
1cc2b66 2026-12-16 Correct name of E-500
7df1d3b 2026-05-31 snapshot 2026-05.csv: +0 -0 ~1
6a2dfed 2026-05-12 update supplier.csv: +0 -0 ~1
43899a0 2026-04-30 snapshot 2026-04.csv: +1 -0 ~2
004dff7 2026-03-31 snapshot 2026-03.csv: +0 -1 ~1
eeecd6e 2026-03-15 snapshot 2026-03-15.csv: +0 -0 ~1
b2cef8d 2026-02-28 snapshot 2026-02.csv: +1 -0 ~1
fb5519f 2026-01-31 csvh: add table prices
132fd63 2026-12-16 Purchasing repository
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
7df1d3b190  2026-05-31 00:00  +0 -0 ~1         snapshot 2026-05.csv: +0 -0 ~1  (delivery 20260531T000000Z-85dcf7-erp)
6a2dfedfaf  2026-05-12 00:00  +0 -0 ~1         update supplier.csv: +0 -0 ~1  (delivery 20260512T000000Z-446047-supplier-x)
43899a08d0  2026-04-30 00:00  +1 -0 ~2         snapshot 2026-04.csv: +1 -0 ~2  (delivery 20260430T000000Z-de1cd0-erp)
004dff7b79  2026-03-31 00:00  +0 -1 ~1         snapshot 2026-03.csv: +0 -1 ~1  (delivery 20260331T000000Z-322d8e-erp)
eeecd6ee7a  2026-03-15 00:00  +0 -0 ~1         snapshot 2026-03-15.csv: +0 -0 ~1  (delivery 20260315T000000Z-e14230-erp)
b2cef8dfbf  2026-02-28 00:00  +1 -0 ~1         snapshot 2026-02.csv: +1 -0 ~1  (delivery 20260228T000000Z-dd1b03-erp)
fb5519fcb6  2026-01-31 00:00  +3 -0 ~0         csvh: add table prices  (edit)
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
fb5519fcb6  2026-01-31 00:00  + sku=B-200  currency=CHF, name=Bolt M8, price=0.40
eeecd6ee7a  2026-03-15 00:00  ~ sku=B-200  price: 0.40 -> 0.41  (delivery 20260315T000000Z-e14230-erp)
004dff7b79  2026-03-31 00:00  ~ sku=B-200  price: 0.41 -> 0.42  (delivery 20260331T000000Z-322d8e-erp)
6a2dfedfaf  2026-05-12 00:00  ~ sku=B-200  price: 0.42 -> 0.45  (delivery 20260512T000000Z-446047-supplier-x)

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
prices: main has 6 state(s), rebuilt/main has 7
common history: 2 state(s), last: b2cef8dfbf snapshot 2026-02.csv: +1 -0 ~1
diverged: 4 later state(s) in main, 5 in rebuilt/main
same content reached on both sides after diverging:
  main 96e5fb22f4 snapshot 2026-03.csv: +0 -1 ~1  ==  rebuilt/main 004dff7b79 snapshot 2026-03.csv: +0 -1 ~1
  main c278320368 snapshot 2026-04.csv: +1 -0 ~2  ==  rebuilt/main 43899a08d0 snapshot 2026-04.csv: +1 -0 ~2
  main 6b2a129003 update supplier.csv: +0 -0 ~1  ==  rebuilt/main 6a2dfedfaf update supplier.csv: +0 -0 ~1
  main 311f1d8a90 Correct name of E-500  ==  rebuilt/main 7df1d3b190 snapshot 2026-05.csv: +0 -0 ~1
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
(here `add`) as `commit:<sha>`:

```
$ csvh history export
date;table;source;label
2026-01-31T00:00:00Z;prices;commit:fb5519fcb6f53241a33e6411ab58cb9e7ae9e469;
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
2026-01-31T00:00:00Z;prices;commit:fb5519fcb6f53241a33e6411ab58cb9e7ae9e469;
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
rebuilt from eeecd6ee7a on: 5 commit(s) rewritten (dry run: nothing written)

$ csvh history rebuild --plan plan.csv --clone ../prices-fixed
2026-03-15T00:00:00Z  prices  delivery:20260315T000000Z-e14230-erp  dropped
2026-04-28T00:00:00Z  prices  delivery:20260428T000000Z-de1cd0-erp  redated  +1 -0 ~2  (commit c147d1234b)
rebuilt from eeecd6ee7a on: 5 commit(s) rewritten; the result is in ../prices-fixed
```

The re-dated delivery's record is renamed after its new date, and the
dropped one's record is gone:

```
$ cd ../prices-fixed
$ csvh log
14910842c9  2026-05-31 00:00  +0 -0 ~1         snapshot 2026-05.csv: +0 -0 ~1  (delivery 20260531T000000Z-85dcf7-erp)
510ea8dc25  2026-05-12 00:00  +0 -0 ~1         update supplier.csv: +0 -0 ~1  (delivery 20260512T000000Z-446047-supplier-x)
c147d1234b  2026-04-28 00:00  +1 -0 ~2         snapshot 2026-04.csv: +1 -0 ~2  (delivery 20260428T000000Z-de1cd0-erp)
96e5fb22f4  2026-03-31 00:00  +0 -1 ~1         snapshot 2026-03.csv: +0 -1 ~1  (delivery 20260331T000000Z-322d8e-erp)
b2cef8dfbf  2026-02-28 00:00  +1 -0 ~1         snapshot 2026-02.csv: +1 -0 ~1  (delivery 20260228T000000Z-dd1b03-erp)
fb5519fcb6  2026-01-31 00:00  +3 -0 ~0         csvh: add table prices  (edit)

$ ls .csvh/deliveries/prices
20260228T000000Z-dd1b03-erp.json
20260331T000000Z-322d8e-erp.json
20260428T000000Z-de1cd0-erp.json
20260512T000000Z-446047-supplier-x.json
20260512T000000Z-446047-supplier-x.keys.csv
20260531T000000Z-85dcf7-erp.json

$ csvh check
ok
```

Without the mid-March extract, the March commit `96e5fb22f4` is the same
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
csvh: error: cannot rebuild: commit:311f1d8a9012d63375bf6404beafbc26ae641d9f at 311f1d8a90 (Correct name of E-500): cell conflict at key (sku=E-500), column name: the new base has 'Spring washer M8 DIN 127', the commit 'Spring lock washer M8'
```

The hand edit changed `E-500`'s name from "Spring washer M8". On top of the
May 20 extract, the name it started from is no longer there, and csvh won't
guess which name is right. Nothing is written; without `--dry`, the clone
folder would be removed again. Strict change-set deliveries fail the same
way, e.g. an `insert` of a key that an inserted snapshot already has.

To go on, decide on the name first: fix the extract file, or rebuild
without it.
