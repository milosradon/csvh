# Branches, merges and conflicts

Branch, switch, merge, push and pull with plain `git` (`csvh git …` in a
standalone repository). The drivers registered by `csvh install` do the
table-specific work, so make sure the clone has them (no `drivers not
installed` warning).

## Branches with edits only: `git rebase`

When every delivery the branch adds is an edit (`csvh commit`,
`csvh group-commit`: patch records), rebase it onto the target and take it
fast-forward:

```
$ git switch catalog-cleanup && git rebase main
$ git switch main && git merge --ff-only catalog-cleanup
```

- csvh's merge driver replays each edit cell by cell; every edit stays its
  own patch delivery, dated by the rebase.
- A cell changed on both sides stops the rebase with a conflict file. In a
  rebase, `_ours` is the target (`main`), `_theirs` the edit being replayed.
  Decide, `csvh resolve`, then `git rebase --continue`.
- Don't rebase a branch with deliveries of files (snapshots, change sets):
  their rows and strict checks would be lost; `csvh check` reports
  snapshots that no longer match. Use `csvh merge`.
- A plain `git merge` of such a branch is reported by the merge guard, which
  points to the rebase.

## Branches with deliveries: `csvh merge`

When the branch to merge has deliveries that this branch doesn't have, merge
it with csvh, not git:

```
$ csvh merge supplier-y
2026-05-06T15:00:00Z  prices  delivery:20260506T150000Z-1c2d3e-supplier-y  merged  +2 -0 ~1  (commit 4f1a2b3c4d)
1 entry of supplier-y replayed at the tip
merged supplier-y (commit 9e8d7c6b5a)
```

- The branch's deliveries are applied again on this branch, by date, with
  their command and strict checks (an `insert` of a key that exists here
  fails). Its hand edits are merged cell by cell. Each becomes its own
  commit, so `log`, `trace`, `timeline` and `show --at` see them as
  deliveries with their own dates.
- Then git merges everything else (code, docs) in a merge commit that has
  the branch as second parent. If other files conflict, the merge stays in
  progress: fix them and `git commit`.
- Deliveries this branch already has (merged before in the other direction)
  are skipped: `already applied`.
- An entry dated before the table's last commit here rewrites history:
  `csvh merge BRANCH --clone DIR` builds the result in a new clone, like
  `backfill`. Without `--clone` it stops and says so.
- A failure (a strict check, a cell changed by hand on both sides) stops
  before anything changes, naming the delivery, key and reason. Fix the data
  on one branch first.
- `--dry` shows what would happen, including each replayed delivery's
  **overrides** (what it sets back of this branch's changes; `--dry
  --overrides` lists them as csv).
- A `snapshot --from` delivery of the branch that sets back this branch's
  changes stops the merge. Decide with `--replay ID=patch` (keep only the
  cells it changed) or `--replay ID=snapshot` (take its rows anyway); ID is
  the delivery's name or a unique prefix, and the option repeats.

A plain `git merge` of such a branch would leave its deliveries off the
first-parent line. The post-merge hook warns right away, `csvh check`
reports it and the pre-push hook refuses it. Undo with
`git reset --keep HEAD^`, then `csvh merge BRANCH`.

## Merging by key

The merge driver first tries git's line merge. If that fails, it merges by
key, cell by cell:

- different cells of the same row changed on each side: both changes kept;
- rows inserted or deleted on one side only: applied;
- the same cell changed differently on both sides, the same key added with
  different values, or a row deleted on one side and changed on the other:
  **conflict**.

```
$ git merge --no-edit catalog-cleanup
csvh: prices: merged data/prices.csv by key
```

## Resolving a conflict

```
$ git merge catalog-cleanup
csvh: prices: 1 conflict(s) merging data/prices.csv; decide them in column _resolved of .csvh/conflicts/prices.csv, then run 'csvh resolve -t prices' (or --ours/--theirs)
CONFLICT (content): Merge conflict in data/prices.csv
```

The table file has **no conflict markers**. It is a valid csv with
everything that merged cleanly, and conflicting cells hold *our* value for
now. The decisions go into `.csvh/conflicts/<table>.csv`, one row per
conflict:

```
sku;_kind;_column;_base;_ours;_theirs;_resolved
A-100;cell;price;0.18;0.20;0.19;
```

`_ours` is the branch you are on, `_theirs` the branch being merged, `_base`
the value before either changed it. In a rebase the roles swap: `_ours` is
the branch rebased onto, `_theirs` the commit being replayed (see below). Fill in `_resolved`:

| `_kind` | meaning | allowed in `_resolved` |
|---|---|---|
| `cell` | both sides changed the same cell | `ours`, `theirs`, `base`, `=<value>` |
| `add-add` | both sides added the key with different values | `ours`, `theirs`, `=<value>` |
| `delete-modify` | one side deleted a row the other changed | `keep`, `delete`, `ours`, `theirs` |

A literal value needs a leading `=` (`=0.195`; a bare `=` is the empty
value). An empty `_resolved` means undecided.

Then:

```
csvh resolve              # applies decisions, deletes the conflict file, stages the table
git commit --no-edit      # in a rebase: git rebase --continue
csvh check
```

`csvh resolve` stops with an error if some conflicts are undecided, unless
`--ours` or `--theirs` decides all remaining ones. `-t TABLE` limits it to
one table (default: every table with conflicts).

How to decide: ask the user unless the rule is clear from context (for
example "the supplier's price always wins"). Show them the conflict rows
with base/ours/theirs.

Safety nets:

- `.csvh/conflicts/` is gitignored, and the pre-commit hook refuses a commit
  while a conflict file is pending.
- Deliveries are refused while a table has pending conflicts.
- After `git merge --abort` the conflict file is stale: it blocks nothing,
  `csvh status` mentions it, `csvh resolve` removes it.

## Rebase conflicts, by example

In a rebase each commit of the branch is replayed on its own: base = the
commit's old parent, `_ours` = the target so far (`main` plus the commits
already replayed), `_theirs` = the commit. Only three things conflict; a
change to different cells or rows, or the same change on both sides, merges
cleanly. The branch below starts from:

```
currency;name;price;sku
CHF;Hex nut M8;0.18;A-100
CHF;Hex bolt M8x40;0.44;B-200
CHF;Lock nut M8;0.27;F-600
```

**`cell`: both sides set the same cell to different values.** The branch
rounds A-100's price to 0.19; a delivery on `main` sets it to 0.20:

```
$ git rebase main
$ cat .csvh/conflicts/prices.csv
sku;_kind;_column;_base;_ours;_theirs;_resolved
A-100;cell;price;0.18;0.20;0.19;
```

**`delete-modify`: one side deletes a row the other changed.** The branch
deletes F-600; a delivery on `main` raises its price to 0.29. Until decided,
the table keeps the row; `keep` keeps it with main's price, `delete` drops it:

```
sku;_kind;_column;_base;_ours;_theirs;_resolved
F-600;delete-modify;;;keep;delete;
```

**`add-add`: both sides add the same key with different values.** The branch
adds `G-700;Wing nut M8;0.35`; an `insert` on `main` adds it with 0.36. Each
differing cell is one line:

```
sku;_kind;_column;_base;_ours;_theirs;_resolved
G-700;add-add;price;;0.36;0.35;
```

**A conflict that comes back.** The branch has two commits on the same cell
(A-100 0.18 → 0.19, then 0.19 → 0.17); `main` sets 0.20. The first commit
stops; deciding `ours` keeps 0.20. The second stops again, because its base
is the branch's own 0.19, which is no longer there:

```
$ csvh resolve --ours
prices: resolved 1 conflict(s); staged data/prices.csv
$ git rebase --continue
[detached HEAD 1b6b13d] Round nut price
$ cat .csvh/conflicts/prices.csv
sku;_kind;_column;_base;_ours;_theirs;_resolved
A-100;cell;price;0.19;0.20;0.17;
```

To avoid deciding the same cell twice, squash a branch's edits of the same
cells into one commit before rebasing.

## Comparing branches

`csvh compare A B` (see [history.md](history.md#compare)) tells whether two
branches or clones hold the same table history by content, where they
diverged, and how many states each has since.

## Fresh clones

`.gitattributes` travels with the repository, but the drivers live in
`.git/config`, which is never cloned. Run `csvh install` once per clone.
Without it, git commits tables in whatever order they are in and merges
them line by line, and `csvh check` (in CI) will reject those commits.

## Standalone repositories

For tables outside any git repository, `csvh init` creates a repository whose
git data lives in `.csvh/git`. Inside an existing git work tree, `csvh init`
creates no git data; it only prepares `.csvh/` and its inbox. Everything works the
same, except that git commands go through `csvh git`:

```
csvh git commit -am "Ana takes over the catalog"
csvh git log --oneline
csvh git switch -c feature
```
