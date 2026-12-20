# Example 2: branches, rebases and conflicts

[Example 1](example-1.md) showed a single line of history. Here, two kinds of
work happen in parallel on the same price list:

- **Ana** applies supplier deliveries on `main`.
- **Ben** cleans up product names on a branch `catalog-cleanup`.

You will see:

- how a branch of edits is brought onto `main`: a `git rebase` that csvh
  merges cell by cell, by key, where git alone would report a conflict,
- a real conflict, the conflict file, and `csvh resolve`,
- comparing two histories with `csvh compare`,
- what happens in a fresh clone,
- standalone mode, for tables that don't live in a git repository.

All output is real csvh output. The table starts like this, created with
`csvh create data/prices.csv --key sku --columns currency,name,price,sku`
and filled by a first snapshot delivery:

```
$ cat data/prices.csv
currency;name;price;sku
CHF;Nut M8;0.18;A-100
CHF;Bolt M8;0.42;B-200
CHF;Spring washer M8;0.07;E-500
CHF;Lock nut M8;0.25;F-600
```

---

## 1. Work on two branches

Ben creates a branch, renames two products and commits the edit with
`csvh commit`, which delivers it as a **patch** (see example 1, section 3):

```
$ git switch -c catalog-cleanup
$ csvh diff
~ sku=A-100  name: Nut M8 -> Hex nut M8
~ sku=B-200  name: Bolt M8 -> Hex bolt M8x40

$ csvh commit -m "Clearer product names"
delivered 20260505T140000Z-e4f766-edit to prices as a patch: +0 -0 ~2 (commit 3834ca12f5)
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
delivered 20260506T060000Z-fcf192-supplier-x to prices: +0 -0 ~2 (commit 7342bf73e6)
```

## 2. Bringing the edits to main: a rebase

Ben's branch holds only edits. Such a branch is **rebased** onto `main`: git
replays its commits one by one on top of `main`, and `main` then takes them
as they are (a fast-forward). Each edit stays its own commit, a patch
delivery with its record, in the order the edits landed on `main`.

Both sides changed the row `B-200`: Ben its name, Ana its price. To git that
is one line changed on both sides, which is a conflict. csvh's merge driver
compares the changes **cell by cell, by key**. The two edits touch different
cells, so they combine:

```
$ git switch catalog-cleanup
$ git rebase main
Rebasing (1/1)
csvh: prices: merged data/prices.csv by key
Successfully rebased and updated refs/heads/catalog-cleanup.

$ git switch main
$ git merge --ff-only catalog-cleanup
Updating 7342bf7..bd8decd
Fast-forward
 .csvh/deliveries/prices/20260505T140000Z-e4f766-edit.json | 9 +++++++++
 data/prices.csv                                           | 4 ++--
 2 files changed, 11 insertions(+), 2 deletions(-)
 create mode 100644 .csvh/deliveries/prices/20260505T140000Z-e4f766-edit.json

$ csvh show --format table
currency  name              price  sku
--------  ----------------  -----  -----
CHF       Hex nut M8        0.18   A-100
CHF       Hex bolt M8x40    0.44   B-200
CHF       Spring washer M8  0.07   E-500
CHF       Lock nut M8       0.27   F-600

$ git log --oneline --graph
* bd8decd Clearer product names
* 7342bf7 Supplier X, May prices
* 99f6ef2 Track the price list
* ebb32f6 csvh: create table prices
```

`B-200` has both Ben's new name and Ana's new price. The driver first tries
git's own line merge, and uses the key merge only when that fails. This
happens automatically, as long as `csvh install` has been run in the clone.

Why not a plain `git merge`? It would combine the tables just as well, but
Ben's edit would then sit beside `main` instead of on it, behind one merge
commit, and `log`, `trace` and `timeline` follow `main`'s own line. csvh's
hooks report such a merge, and say what to do instead: for a branch of
edits the rebase, for a branch with deliveries of files `csvh merge`, which
replays them with their dates and strict checks (see
[the plan](plan.md), 5d).

## 3. A real conflict

Ben goes on on his branch: he adds a product and rounds the nut price.

```
$ git switch catalog-cleanup
$ csvh diff
~ sku=A-100  price: 0.18 -> 0.19
+ sku=G-700  currency=CHF, name=Wing nut M8, price=0.35

$ csvh commit -m "Add wing nut, round nut price"
delivered 20260507T080000Z-87648a-edit to prices as a patch: +1 -0 ~1 (commit f5df09c63b)
```

At the same time the supplier sends a new price for the same nut:

```
$ git switch main
$ cat .csvh/inbox/may-2.csv
sku;price
A-100;0.20

$ csvh update --file may-2.csv --label supplier-x -m "Supplier X, nut price"
delivered 20260507T100000Z-6d2af8-supplier-x to prices: +0 -0 ~1 (commit 87f57ce78f)
```

Now the same **cell** has changed on both sides: the price of `A-100` is
0.20 on `main` and 0.19 on the branch. No merge can decide that for you, so
the rebase stops:

```
$ git switch catalog-cleanup
$ git rebase main
Rebasing (1/1)
csvh: prices: 1 conflict(s) merging data/prices.csv; decide them in column _resolved of .csvh/conflicts/prices.csv, then run 'csvh resolve -t prices' (or --ours/--theirs)
Auto-merging data/prices.csv
CONFLICT (content): Merge conflict in data/prices.csv
error: could not apply f5df09c... Add wing nut, round nut price
...
```

The table file contains no conflict markers. It is still a valid csv:
everything that merged cleanly (here the new `G-700`) is already in it, and
conflicting cells hold *our* value for now. The decisions go in a separate
**conflict file**, one row per conflict:

```
$ git status --short
A  .csvh/deliveries/prices/20260507T080000Z-87648a-edit.json
UU data/prices.csv

$ csvh status
on branch (detached), edition 1
prices (data/prices.csv): modified +1 -0 ~0  [unresolved conflicts; run 'csvh resolve']

$ cat .csvh/conflicts/prices.csv
sku;_kind;_column;_base;_ours;_theirs;_resolved
A-100;cell;price;0.18;0.20;0.19;
```

`_base` is the value before either side changed it. In a rebase, `_ours` is
the branch being rebased *onto* (`main`, the supplier's 0.20), and
`_theirs` the edit being replayed (Ben's 0.19). That is git's convention: a
rebase replays your commits onto theirs, so the roles swap compared with a
merge. Fill in `_resolved` with your decision. Any editor or spreadsheet
will do:

| Kind of conflict | What it means | Allowed in `_resolved` |
|---|---|---|
| `cell` | both sides changed the same cell | `ours`, `theirs`, `base`, or `=<value>` |
| `add-add` | both sides added the same key with different values | `ours`, `theirs`, or `=<value>` |
| `delete-modify` | one side deleted a row the other changed | `keep`, `delete`, `ours`, `theirs` |

A literal value needs the `=` in front (`=0.195`; `=` alone means an empty
value), so it can't be mistaken for a keyword. An empty `_resolved` always
means "not decided yet".

The supplier's price wins, so Ben writes `ours`:

```
$ cat .csvh/conflicts/prices.csv
sku;_kind;_column;_base;_ours;_theirs;_resolved
A-100;cell;price;0.18;0.20;0.19;ours

$ csvh resolve
prices: resolved 1 conflict(s); staged data/prices.csv

$ git status --short
A  .csvh/deliveries/prices/20260507T080000Z-87648a-edit.json
M  data/prices.csv

$ git rebase --continue
[detached HEAD 120f514] Add wing nut, round nut price
 2 files changed, 10 insertions(+)
 create mode 100644 .csvh/deliveries/prices/20260507T080000Z-87648a-edit.json
Successfully rebased and updated refs/heads/catalog-cleanup.
```

`csvh resolve` wrote the decisions into the table, deleted the conflict file
and staged the table. If some conflicts are still undecided, it stops with an
error, unless `--ours` or `--theirs` decides all of the remaining ones at once.

Some safety nets:

- **Conflict files are never committed.** `.csvh/conflicts/` is ignored, and
  the pre-commit hook refuses a commit while a conflict file is pending. A
  plain `git add` can't commit an unresolved conflict by accident.
- **Deliveries wait.** csvh refuses deliveries to a table with pending
  conflicts.
- **Aborting is fine.** After `git rebase --abort` (or `git merge --abort`)
  the conflict file is stale: it blocks nothing, `csvh status` mentions it,
  and `csvh resolve` removes it.

`main` takes the rebased branch. The result has the wing nut from Ben and the
nut price from the supplier, and every change on `main` is a delivery of its
own:

```
$ git switch main
$ git merge --ff-only catalog-cleanup

$ csvh show --format table
currency  name              price  sku
--------  ----------------  -----  -----
CHF       Hex nut M8        0.20   A-100
CHF       Hex bolt M8x40    0.44   B-200
CHF       Spring washer M8  0.07   E-500
CHF       Lock nut M8       0.27   F-600
CHF       Wing nut M8       0.35   G-700

$ csvh log
120f514477  2026-05-07 16:00  +1 -0 ~0         Add wing nut, round nut price  (delivery 20260507T080000Z-87648a-edit)
87f57ce78f  2026-05-07 12:00  +0 -0 ~1         Supplier X, nut price  (delivery 20260507T100000Z-6d2af8-supplier-x)
bd8decdda3  2026-05-06 15:00  +0 -0 ~2         Clearer product names  (delivery 20260505T140000Z-e4f766-edit)
7342bf73e6  2026-05-06 08:00  +0 -0 ~2         Supplier X, May prices  (delivery 20260506T060000Z-fcf192-supplier-x)
99f6ef2a99  2026-05-04 09:00  +4 -0 ~0         Track the price list  (delivery 20260504T070000Z-417f4e-prices)
ebb32f6dd1  2026-05-04 09:00  +0 -0 ~0         csvh: create table prices  (create)

$ csvh check
ok
```

On `main`, Ben's second edit only adds the wing nut (`+1 -0 ~0`): the nut
price it set was decided for the supplier's. A rebased edit is
dated by its new commit, the time of the rebase (the names were changed on
May 5 and reached `main` on May 6). Its record keeps its name, so it still
tells when the edit was made.

## 4. Comparing two histories

`csvh compare` lines up the first-parent histories of two revisions by
**content**. Commit ids don't matter: two commits that reached the same table
state count as the same state. Before Ben's second rebase in section 3, the
two branches had drifted apart by one state each:

```
$ csvh compare main catalog-cleanup
prices: main has 5 state(s), catalog-cleanup has 5
common history: 4 state(s), last: bd8decdda3 Clearer product names
diverged: 1 later state(s) in main, 1 in catalog-cleanup
```

After the rebase and the fast-forward, both histories are the same:

```
$ csvh compare main catalog-cleanup
prices: main has 6 state(s), catalog-cleanup has 6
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
installed the post-merge hook
installed the pre-push hook

$ csvh status
on branch main, edition 1
prices (data/prices.csv): clean
```

Without the drivers, git would commit the table in whatever order it is in,
and merges and rebases would fall back to line merges. Plain `git` can't
detect this on its own. That's why `csvh check` belongs in CI: it rejects any
commit whose table isn't canonical, whichever clone it came from.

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
installed the post-merge hook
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
delivered 20260508T070000Z-ed8227-tasks to tasks: +2 -0 ~0 (commit 6a06bda7d8)
```

Everything works as before. The only difference: plain `git` doesn't find
this repository, so run git commands through `csvh git`:

```
$ csvh diff
~ id=2  owner: Ben -> Ana

$ csvh commit -m "Ana takes over the catalog"
delivered 20260508T073000Z-9fcf70-edit to tasks as a patch: +0 -0 ~1 (commit e45a2942f8)

$ csvh git log --oneline
e45a294 Ana takes over the catalog
6a06bda snapshot tasks.csv: +2 -0 ~0
ebeeecb csvh: create table tasks

$ csvh log
e45a2942f8  2026-05-08 09:30  +0 -0 ~1         Ana takes over the catalog  (delivery 20260508T073000Z-9fcf70-edit)
6a06bda7d8  2026-05-08 09:00  +2 -0 ~0         snapshot tasks.csv: +2 -0 ~0  (delivery 20260508T070000Z-ed8227-tasks)
ebeeecbdc1  2026-05-08 09:00  +0 -0 ~0         csvh: create table tasks  (create)
```

`csvh git` passes any git command through: `branch`, `switch`, `rebase`,
`merge`, `push`, `pull`… so branches, rebases and conflicts work just as in
sections 1–4. Inside an existing git work tree, `csvh init` creates no git
data of its own: it prepares `.csvh/` and the inbox `.csvh/inbox/`, and
installs the drivers.

---

## Cheat sheet

| Task | Command |
|---|---|
| branch, switch | plain `git` (or `csvh git …` in standalone mode) |
| bring a branch of edits onto main | on the branch `git rebase main`, then on main `git merge --ff-only BRANCH` |
| merge a branch with deliveries of files | `csvh merge BRANCH` |
| what is still conflicting? | `csvh status`, `.csvh/conflicts/<table>.csv` |
| decide conflicts | fill in `_resolved`, then `csvh resolve [-t T]`, then `git rebase --continue` |
| decide everything for one side | `csvh resolve --ours` / `--theirs` (in a rebase, ours is the branch rebased onto) |
| compare two histories | `csvh compare A B` |
| new clone | `csvh install` (once) |
| guard against clones without csvh | `csvh check` in CI |
| table outside any git repo | `csvh init`, then `csvh git …` for git commands |
