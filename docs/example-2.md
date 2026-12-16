# Example 2: branches, merges and conflicts

[Example 1](example-1.md) showed a single line of history. Here, two kinds of
work happen in parallel on the same price list:

- **Ana** applies supplier deliveries on `main`.
- **Ben** cleans up product names on a branch `catalog-cleanup`.

You will see:

- a merge that git alone would report as a conflict, but csvh merges cleanly
  by key,
- a real conflict, the conflict file, and `csvh resolve`,
- comparing two histories with `csvh compare`,
- what happens in a fresh clone,
- standalone mode, for tables that don't live in a git repository.

All output is real csvh output. The table starts like this, created with
`csvh create data/prices.csv --key sku --columns currency,name,price,sku`
and filled by a first snapshot delivery:

```
currency;name;price;sku
CHF;Nut M8;0.18;A-100
CHF;Bolt M8;0.42;B-200
CHF;Spring washer M8;0.07;E-500
CHF;Lock nut M8;0.25;F-600
```

---

## 1. Work on two branches

Ben creates a branch, renames two products and commits:

```
$ git switch -c catalog-cleanup
$ csvh diff
~ sku=A-100  name: Nut M8 -> Hex nut M8
~ sku=B-200  name: Bolt M8 -> Hex bolt M8x40

$ git commit -am "Clearer product names"
```

Meanwhile, on `main`, Ana applies new prices from the supplier. `update`
changes only the columns that are in the file, here `price`:

```
$ git switch main
$ cat .csvh/inbox/may.csv
sku;price
B-200;0.44
F-600;0.27

$ csvh update --file may.csv --label supplier-x -m "Supplier X, May prices"
delivered 20260506T060000Z-fcf192-supplier-x to prices: +0 -0 ~2 (commit 804bbab33d)
```

## 2. A merge that git alone couldn't do

Both sides changed the row `B-200`: Ben changed its name, Ana its price. To
git that is one line changed on both sides, which is a conflict. csvh's merge
driver compares the changes **cell by cell, by key**. The two edits touch
different cells, so they combine:

```
$ git merge --no-edit catalog-cleanup
csvh: prices: merged data/prices.csv by key
Auto-merging data/prices.csv
Merge made by the 'ort' strategy.
 data/prices.csv | 4 ++--
 1 file changed, 2 insertions(+), 2 deletions(-)

$ csvh show --format table
currency  name              price  sku
--------  ----------------  -----  -----
CHF       Hex nut M8        0.18   A-100
CHF       Hex bolt M8x40    0.44   B-200
CHF       Spring washer M8  0.07   E-500
CHF       Lock nut M8       0.27   F-600
```

`B-200` has both Ben's new name and Ana's new price. The driver first tries
git's own line merge, and uses the key merge only when that fails. This
happens automatically, as long as `csvh install` has been run in the clone.

```
$ git log --oneline --graph
*   c572320 Merge branch 'catalog-cleanup'
|\
| * ddb21b5 Clearer product names
* | 804bbab Supplier X, May prices
|/
* 2dd9988 Track the price list
```

## 3. A real conflict

Ben brings his branch up to date, adds a product and rounds the nut price:

```
$ git switch catalog-cleanup
$ git merge main
$ csvh diff
~ sku=A-100  price: 0.18 -> 0.19
+ sku=G-700  currency=CHF, name=Wing nut M8, price=0.35

$ git commit -am "Add wing nut, round nut price"
```

At the same time the supplier sends a new price for the same nut:

```
$ git switch main
$ cat .csvh/inbox/may-2.csv
sku;price
A-100;0.20

$ csvh update --file may-2.csv --label supplier-x -m "Supplier X, nut price"
delivered 20260507T100000Z-6d2af8-supplier-x to prices: +0 -0 ~1 (commit ff2a0cdbe9)
```

Now the same **cell** has changed on both sides: the price of `A-100` is
0.20 on `main` and 0.19 on the branch. No merge can decide that for you:

```
$ git merge catalog-cleanup
csvh: prices: 1 conflict(s) merging data/prices.csv; decide them in column _resolved of .csvh/conflicts/prices.csv, then run 'csvh resolve -t prices' (or --ours/--theirs)
Auto-merging data/prices.csv
CONFLICT (content): Merge conflict in data/prices.csv
Automatic merge failed; fix conflicts and then commit the result.
```

The table file contains no conflict markers. It is still a valid csv:
everything that merged cleanly (here the new `G-700`) is already in it, and
conflicting cells hold *our* value for now. The decisions go in a separate
**conflict file**, one row per conflict:

```
$ git status --short
UU data/prices.csv

$ csvh status
on branch main, edition 1
prices (data/prices.csv): modified +1 -0 ~0  [unresolved conflicts; run 'csvh resolve']

$ cat .csvh/conflicts/prices.csv
sku;_kind;_column;_base;_ours;_theirs;_resolved
A-100;cell;price;0.18;0.20;0.19;
```

`_base` is the value before either side changed it, `_ours` the value on the
branch you are on (`main`), `_theirs` the value on the branch being merged.
Fill in `_resolved` with your decision. Any editor or spreadsheet will do:

| Kind of conflict | What it means | Allowed in `_resolved` |
|---|---|---|
| `cell` | both sides changed the same cell | `ours`, `theirs`, `base`, or `=<value>` |
| `add-add` | both sides added the same key with different values | `ours`, `theirs`, or `=<value>` |
| `delete-modify` | one side deleted a row the other changed | `keep`, `delete`, `ours`, `theirs` |

A literal value needs the `=` in front (`=0.195`; `=` alone means an empty
value), so it can't be mistaken for a keyword. An empty `_resolved` always
means "not decided yet".

The supplier's price wins, so Ana writes `ours`:

```
$ cat .csvh/conflicts/prices.csv
sku;_kind;_column;_base;_ours;_theirs;_resolved
A-100;cell;price;0.18;0.20;0.19;ours

$ csvh resolve
prices: resolved 1 conflict(s); staged data/prices.csv

$ git status --short
M  data/prices.csv

$ git commit --no-edit
```

`csvh resolve` wrote the decisions into the table, deleted the conflict file
and staged the table. If some conflicts are still undecided, it stops with an
error, unless `--ours` or `--theirs` decides all of the remaining ones at once.

Some safety nets:

- **Conflict files are never committed.** `.csvh/conflicts/` is ignored, and
  the pre-commit hook refuses a commit while a conflict file is pending. A
  plain `git add` can't commit an unresolved merge by accident.
- **Deliveries wait.** csvh refuses deliveries to a table with pending
  conflicts.
- **Aborting is fine.** After `git merge --abort` the conflict file is stale:
  it blocks nothing, `csvh status` mentions it, and `csvh resolve` removes it.

The result has the wing nut from Ben and the nut price from the supplier:

```
$ csvh show --format table
currency  name              price  sku
--------  ----------------  -----  -----
CHF       Hex nut M8        0.20   A-100
CHF       Hex bolt M8x40    0.44   B-200
CHF       Spring washer M8  0.07   E-500
CHF       Lock nut M8       0.27   F-600
CHF       Wing nut M8       0.35   G-700

$ csvh log
6ec194797c  2026-05-07 16:00  +1 -0 ~0         Merge branch 'catalog-cleanup'  (edit)
ff2a0cdbe9  2026-05-07 12:00  +0 -0 ~1         Supplier X, nut price  (delivery 20260507T100000Z-6d2af8-supplier-x)
c57232023b  2026-05-06 15:00  +0 -0 ~2         Merge branch 'catalog-cleanup'  (edit)
804bbab33d  2026-05-06 08:00  +0 -0 ~2         Supplier X, May prices  (delivery 20260506T060000Z-fcf192-supplier-x)
2dd9988aa3  2026-05-04 09:00  +4 -0 ~0         Track the price list  (edit)

$ csvh check
ok
```

`csvh log` follows the **first-parent** history of the current branch:
the commits as `main` saw them. A merge commit shows what the merge brought
into `main` (here: one new row). Ben's commits on the branch don't appear one
by one. Run `csvh log` on his branch to see those. A commit that doesn't
change the table (for example a merge whose result equals `main`) isn't
listed at all.

## 4. Comparing two histories

`csvh compare` lines up the first-parent histories of two revisions by
**content**. Commit ids don't matter: two commits that reached the same table
state count as the same state.

```
$ csvh compare main catalog-cleanup
prices: main has 5 state(s), catalog-cleanup has 4
common history: 3 state(s), last: c57232023b Merge branch 'catalog-cleanup'
diverged: 2 later state(s) in main, 1 in catalog-cleanup
```

After Ben merges `main` into his branch, both histories are the same in
content:

```
$ git switch catalog-cleanup
$ git merge main
$ csvh compare main catalog-cleanup
prices: main has 5 state(s), catalog-cleanup has 5
the histories are identical in content
```

`compare` also works across repositories. Fetch the other repository's branch
first, then compare:

```
$ git fetch <url> main:refs/remotes/other/main
$ csvh compare main other/main
```

This also finds out whether two copies that were maintained separately ever
held the same tables, even though their commits are unrelated.

## 5. A fresh clone

The `.gitattributes` file travels with the repository, but the drivers it
names are registered in `.git/config`, and git never clones that. A new clone
therefore needs `csvh install` once. Until then, every csvh command warns:

```
$ git clone shop shop-ben && cd shop-ben
$ csvh status
warning: csvh drivers not installed in this clone; run 'csvh install'
on branch main, edition 1
prices (data/prices.csv): clean

$ csvh install
registered the csvh filter, diff and merge drivers in the git config
installed the pre-commit hook
installed the pre-push hook

$ csvh status
on branch main, edition 1
prices (data/prices.csv): clean
```

Without the drivers, git would commit the table in whatever order it is in,
and merges would fall back to line merges. Plain `git` can't detect this on
its own. That's why `csvh check` belongs in CI: it rejects any commit whose
table isn't canonical, whichever clone it came from.

## 6. Standalone mode: no git repository needed

Not every table lives in a git repository. `csvh init` creates a
**standalone** csvh repository. Its git data lives in `.csvh/git`, so the
folder doesn't look like a git repository to other tools:

```
$ cat tasks.csv
id;topic;owner
1;Pricing;Ana
2;Catalog;Ben

$ csvh init
initialized a standalone csvh repository in /home/ana/notes (git dir: .csvh/git; use 'csvh git ...' for git commands)
registered the csvh filter, diff and merge drivers in the git config
installed the pre-commit hook
installed the pre-push hook

```

A table's file must not exist when the table is created, and its rows come
from deliveries. So move the list aside, create the table with its columns,
and deliver the list as the first snapshot:

```
$ mv tasks.csv .csvh/inbox/
$ csvh create tasks.csv --key id --like .csvh/inbox/tasks.csv
created table tasks (tasks.csv, columns: id, owner, topic; key: id); fill it with a delivery, e.g. 'csvh snapshot -t tasks --file FILE'

$ csvh snapshot --file .csvh/inbox/tasks.csv
delivered 20260508T090000Z-ed8227-tasks to tasks: +2 -0 ~0 (commit a8f8d4108c)
```

Everything works as before. The only difference: plain `git` doesn't find
this repository, so run git commands through `csvh git`:

```
$ csvh diff
~ id=2  owner: Ben -> Ana

$ csvh git commit -am "Ana takes over the catalog"
$ csvh git log --oneline
1c3be99 Ana takes over the catalog
a8f8d41 snapshot tasks.csv: +2 -0 ~0
25e6881 csvh: create table tasks

$ csvh log
1c3be99871  2026-05-08 09:00  +0 -0 ~1         Ana takes over the catalog  (edit)
a8f8d4108c  2026-05-08 09:00  +2 -0 ~0         snapshot tasks.csv: +2 -0 ~0  (delivery 20260508T090000Z-ed8227-tasks)
25e6881a85  2026-05-08 09:00  +0 -0 ~0         csvh: create table tasks  (create)
```

`csvh git` passes any git command through: `branch`, `switch`, `merge`,
`push`, `pull`… so branches, merges and conflicts work just as in sections
1–4. Inside an existing git work tree, `csvh init` creates no git data of its
own: it prepares `.csvh/` and the inbox `.csvh/inbox/`, and installs the
drivers.

---

## Cheat sheet

| Task | Command |
|---|---|
| branch, switch, merge | plain `git` (or `csvh git …` in standalone mode) |
| what is still conflicting? | `csvh status`, `.csvh/conflicts/<table>.csv` |
| decide conflicts | fill in `_resolved`, then `csvh resolve [-t T]` |
| decide everything for one side | `csvh resolve --ours` / `--theirs` |
| compare two histories | `csvh compare A B` |
| new clone | `csvh install` (once) |
| guard against clones without csvh | `csvh check` in CI |
| table outside any git repo | `csvh init`, then `csvh git …` for git commands |
