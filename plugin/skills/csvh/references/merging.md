# Branches, merges and conflicts

Branch, switch, merge, push and pull with plain `git` (`csvh git …` in a
standalone repository). The drivers registered by `csvh install` do the
table-specific work, so make sure the clone has them (no `drivers not
installed` warning).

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
the value before either changed it. Fill in `_resolved`:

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
git commit --no-edit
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
