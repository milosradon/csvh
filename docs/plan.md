# csvh v2 – plan

Status: complete; all open questions are settled.

## Context
v1 (commit `4e7b1da`) keeps a separate history in a bare git repo in `.csvh/`, which is gitignored. That creates two histories that drift apart. The csvh history is never shared through push and clone, the two sets of branches have no relation, and neither side can merge properly. v1 also handles only one table per directory, and the table's file name lives only in local config.

v2 changes this:
- **One history, the outer git repo.** csvh becomes a layer on top of git. It has its own git repo only when no outer repo exists.
- **Several tables per repo.** Table names and keys are part of the history.
- **Patches as csv tables.** You can apply them, derive them from history, list them as a cascade, and squash them. Received patches keep their provenance without being stored again.
- **Large tables.** Streaming algorithms, and optional sharded storage.

## Decisions

### 1. History lives in git (option A)
- **Inside a git repo:** each table is a normal tracked file, and csvh hooks into git through `.gitattributes`:
  - a **clean filter**, `csvh filter-clean`, stores the canonical form. An edit that only reorders rows or columns is then "no change" to git itself (`git status` and `git diff` stay quiet).
  - a **diff driver** makes `git diff` / `git log -p` show row and cell diffs instead of line diffs.
  - a **merge driver** merges by key: a 3-way merge per key and column, with conflicts reported per cell.
- `.gitattributes` is versioned. The driver definitions belong in `.git/config`, so every clone runs `csvh install` once.
- **Branching, log, push and clone are plain git.** csvh does not wrap them, apart from table-aware views such as `csvh log -t T` (see 11).
- **Standalone (no outer repo):** `csvh init` creates the git dir at `.csvh/git` (`GIT_DIR=.csvh/git`, worktree = root). Everything else behaves identically.

### 2. `.csvh/` is a tracked directory of metadata
- **Location.** There is one `.csvh/` per repository, at the root of the work tree: the outer repo's top level, or the directory where `csvh init` ran in standalone mode. csvh finds it by walking up from the current directory.
- **Working files.** A table's working csv sits wherever the user keeps it inside the work tree. Its path is recorded in `tables.json`, relative to the root.
  - `file` storage: the working csv *is* the tracked file. Its blob holds the canonical form, through the clean filter. Row commands and editors change it in place, in the user's order. A `git checkout` writes the canonical order back.
  - `sharded` storage: the working csv is at the same path but gitignored. Shards are the tracked form, and csvh writes the working csv from them.

```
.csvh/
  tables.json                         # name -> {path, key, storage, keep_originals}
  patches/<table>/<ts>-<hash>-<label>.json  # patch manifests (see 5)
  patches/<table>/<ts>-<hash>-<label>.keys.csv   # key set, only for partial patches
  originals/<table>/...               # only if keep_originals
  data/<table>/<shard>.csv            # only for storage = sharded
  git/                                # only standalone; gitignored by its own .gitignore
```
- Table names are recorded in history, which fixes v1's local-only file name.
- `csvh mv <table> <newpath>` renames the file and updates `tables.json` in one commit.
- Table commands are listed in section 11. Commands that act on one table take `-t/--table`, which defaults to the only table.

### 3. Canonical form, sorted by key
- Columns are sorted by name. Rows are sorted by the key tuple, and by the full row when the table has no key. Keys are unique, so the order is still fully deterministic.
- This replaces v1's sort by full row. A row with a given key stays in place across versions, which allows merge-joins and gives git good deltas.
- The key is fixed (see 4b). Changing it would re-sort the table and needs the future history-rewrite feature.

### 4. Streaming core, so large tables work
- Apply, squash and `check` are merge-joins over key-sorted streams and use constant memory.
- The working files are not sorted. csvh canonicalizes them with an external sort: sorted runs in temp files, then `heapq.merge`. Below a size threshold it sorts in memory.
- Key uniqueness is checked during the same pass.

### 4a. Use git's own diff where possible
Canonical blobs are sorted by key, so git's line diff of two canonical blobs is already aligned by key. csvh uses git for diffing and adds only the step that interprets rows:
- **Skip by hash.** Tables and shards with the same blob id are equal, and git's tree diff (`git diff --raw A B -- <paths>`) finds changed tables and shards without reading any contents. With sharded storage only the changed shards are diffed at all.
- **Line diff → row diff.** For changed blobs, run `git diff -U0` (one batched call), then pair `-`/`+` lines by key: `~` changed, or only `-` / only `+`. The pairing is a pure function in layer 1 that takes line hunks as input and knows nothing about git.
- **Decision: no fallbacks for now.** The cases below are errors (see 4b). The streaming merge-join (layer 1) stays only for apply, squash and `check`. The cases were: when the header differs (every line changes), the key differs, a blob is over `core.bigFileThreshold` (git treats it as binary), there is no git (diffing two plain files), or the hunks cut through multi-line quoted fields.
- **Merging:** first try `git merge-file` on the canonical blobs. Its clean results are taken as they are. On a conflict, the key-aware 3-way merge in layer 1 decides. git also reports changes to adjacent rows as a conflict, and the key-aware merge often resolves those.

### 4b. Constants (fixed at creation; changing one is an error for now)
A later "rewrite history" feature can copy the history, change a constant, and replay everything. Until then:

| Scope | Constant | Why it's fixed |
|---|---|---|
| repo | canonical format version (dialect, encoding, quoting, sort rule) | every blob depends on it |
| repo | location of `.csvh/` (root of the work tree) | anchor for all paths |
| table | name (identity in `tables.json`, manifests, shard dirs) | referenced throughout history |
| table | key columns | defines the canonical row order, matching, merge and patches |
| table | storage mode (`file` / `sharded`) | changes how the table is laid out in history |
| table | shard count and hash function (sharded) | changing them moves every row |
| table | column set | a header change makes every line differ in git's diff |

These can be changed in an ordinary commit: path (`csvh mv`), `keep_originals`, and of course the rows.

Fallback cases that are now errors:
- no git repo (standalone mode creates one anyway),
- a key change,
- a column change,
- a blob over `core.bigFileThreshold` in `file` storage (use `sharded` instead),
- a newline inside a cell value, which csvh rejects in tables and patches so that one row is always one line.

Merges: if `git merge-file` reports a conflict, the key-aware 3-way merge decides (layer 1). Only real per-cell conflicts are reported.

### 5. Deliveries: patches and snapshots
There are three kinds of delivery. All of them read a csv file (`--file F`, or `--file -` for stdin, in which case provenance records `stdin`). The command states the intent; the file content never has to be interpreted.

| Command | File content | Meaning |
|---|---|---|
| `csvh apply -t T --file F` | key columns, some other columns, optional `_op` per row | patch with mixed operations |
| `csvh insert\|update\|upsert\|delete -t T --file F` | the same without `_op` | patch with one operation for every row |
| `csvh snapshot -t T --file F` | exactly the table's columns, no `_op` | replace the whole table |

**Patch format.** A patch has the key columns, the columns it changes (a column that isn't in the file is left untouched), and for `apply` an optional `_op` column:
- `upsert` (the default): insert or update.
- `insert`: fails if the key exists. `append` is an alias of the `insert` command. Physical row order means nothing in history, so "at the end" has no meaning there. v1's deferred key check is dropped, because a patch with duplicate keys is invalid.
- `update`: fails if the key is missing; only the patch's columns change.
- `delete`: only the key columns are needed.

The row commands reject a file with an `_op` column; mixed operations belong in `apply`. The name `_op` can be configured if a table already has such a column.

**Snapshot.** The file becomes the new table: rows that aren't in it are deleted, and the others are inserted or updated. It must have exactly the table's column set (columns are fixed, and with a missing column it would be unclear whether to keep or clear its values), unique keys, and no `_op` column. Full extracts from a source are delivered this way, so that rows the source dropped are removed.

**Rules for every delivery.**
- **Exactly one commit.** It contains the table change and the manifest and nothing else (`git commit -- <paths>`, so anything else you have staged is left alone). Without `-m` the message is generated, e.g. `upsert supplier.csv: +12 -0 ~40`. Because each commit holds one delivery, every manifest can be rebuilt from the table state of its own commit. Two deliveries in one commit could touch the same keys, and then the first one could no longer be rebuilt.
- **A clean table is required:** the working file has to equal HEAD. Otherwise a hand edit and a delivery would end up mixed in one commit, and `check` couldn't explain the commit. Commit or discard hand edits first.
- **`--dry`** runs all checks: the file format, the key rules (`insert`/`update`), the fixed properties and the clean table. It then prints what would happen, as the row diff (`+`/`-`/`~` with per-cell old → new) followed by the summary line the commit message would carry. It writes nothing: no table change, no manifest, no commit. The exit code is the one the real run would return, so `--dry` can validate a delivery in scripts or CI. `--dry --summary` prints only the summary line, which is useful for large deliveries.
- **Hand edits stay possible.** You edit the csv and commit it with git. Such commits have no manifest, and the cascade shows them as derived patches.

**Manifest instead of a stored copy.** Every delivery is fully determined by the table state of its own commit plus a small manifest:
- **Patch:** the received rows equal the resulting table restricted to the patch's keys and columns. The manifest stores the command (`apply` or the row operation), the column list, the key set (`all`, or a `.keys.csv`), the `_op` per key where it varies, and the deleted keys.
- **Snapshot:** the resulting table *is* the delivered file. The manifest stores only `snapshot`; the deleted keys follow from the parent commit.
- **Always:** provenance, i.e. the hash of the original bytes, file name, received time, and an optional label.

A full copy delivered as an upsert or a snapshot costs only the manifest. `csvh patch show <manifest>` rebuilds the received patch from the commit that applied it. `keep_originals = true` also stores the original bytes, for strict audits.

**Manifest names.** Names look like `<UTC timestamp>-<first 6 hex of the sha256 of the original bytes>-<label>`, e.g. `20261212T153000Z-3fa9c1-supplier.json`. Deliveries received on parallel branches can't collide, and sorting by name gives the order they were received in. The cascade order itself always comes from the commit history, not from the names.

**Cascade.**
- `csvh patch derive <rev>` returns the effective change made by a commit as a patch csv. This works for every commit, including hand edits.
- `csvh log -t T [A..B] [--patches]` lists the cascade: one line per commit that touched the table, marked as a delivery (with its manifest) or a hand edit. `--patches` also prints each change as a patch: the rebuilt delivery where a manifest exists, the derived patch otherwise.
- `csvh squash A..B` collapses the cascade into one patch. For each key and column the last write wins, and a delete followed by an upsert becomes an insert.
- `csvh check` (section 10) replays the stored manifests and checks that they reproduce each recorded table state.

### 6. Per-table options (`tables.json`)
| Option | Values (default first) |
|---|---|
| `storage` | `file` (tracked csv with filters) · `sharded` |
| `keep_originals` | `false` · `true` |

**`sharded` storage.** The canonical table is split by key hash into `.csvh/data/<table>/<shard>.csv`, which git tracks. The working csv is gitignored. `csvh stage -t T` takes the place of `git add`: it splits the working csv into shards and stages them. `csvh checkout -t T` writes the working csv from the shards, and a post-checkout/post-merge hook installed by `csvh install` runs it automatically. A commit only stores the shards that changed, so delta compression keeps working and no single file grows past host limits. Diff and merge run per shard. The storage mode is fixed (see 4b), so converting a table needs the future history-rewrite feature. Git LFS is not supported, because it breaks deltas and gets in the way of the clean filter.

### 7. CLAUDE.md
Update the "Developer details" section: `.csvh/` is tracked metadata (tables, patch manifests, shards). The history is the outer git repo, or `.csvh/git` when there is no outer repo. Also document the patch semantics and the per-table options.

### 8. Architecture: one package, one subpackage per layer
```
src/csvh/
  csvio/      L0  canonical dialect, row validation (field count, no newlines)
  algebra/    L1  schema, sorted streams, external sort, hunks→rows, apply,
                  squash, merge3, patch + manifest model          (pure)
  gitx/       L2g typed git adapter, persistent cat-file --batch  (no table knowledge)
  store/      L2  table storage: file | sharded
  domain/     L3  registry + constants, manifests, history, diff/merge services
  workflows/  L4  add, rm, mv, apply + row ops, stage/checkout, log, diff, compare, check, resolve, install
  entry/      L5  cli, git drivers (clean/diff/merge), hooks
```
- **Imports only go downward.** `algebra` and `csvio` must not import `gitx`, and `store` and `gitx` are siblings above `algebra`, with `store` allowed to use `gitx`. `tests/test_layers.py` parses each module's imports with `ast` and fails if any import goes upward or sideways in a way that isn't allowed. There are no extra dependencies.
- **Each subpackage exposes its public API in `__init__.py`.** Other layers import only from there, never from a subpackage's internal modules (the test checks this as well).
- **Git filters start as one process per file** (`filter.csvh.clean = csvh filter-clean %f`). The driver code in `entry` stays a thin wrapper around a `domain` function that takes a path and an input stream and returns canonical bytes. Switching later to the long-running protocol (`filter.<name>.process`) then only changes `entry` and the config that `csvh install` writes.
- **Errors.** There is one base class, `CsvhError`. Each layer defines its own subclass in its own subpackage: `CsvFormatError` (L0), `SchemaError` / `PatchError` (L1), `GitError` (L2g, carries git's stderr) and `ConstantViolation` (L3). Only `entry` turns them into messages and exit codes:

  | Exit code | Meaning |
  |---|---|
  | 0 | success |
  | 1 | user or data error (`CsvFormatError`, `SchemaError`, `PatchError`, other `CsvhError`) |
  | 2 | usage error (argparse) |
  | 3 | `GitError` |
  | 4 | `ConstantViolation` |

  Exceptions that aren't a `CsvhError` are bugs and show a traceback. Git drivers follow git's conventions: a failed clean filter makes git refuse the operation, and a merge driver signals a conflict with a non-zero exit, not an error.
- **Reuse from v1:** `table.py` → `csvio` + `algebra` (sort key changes to key-first), `ops.py` → `algebra` patch application, `diff.py` → replaced by hunk pairing in `algebra` plus the diff service in `domain`, `store.py` → split into `gitx` (generic) and `domain`/`store`, `cli.py` → `entry`.

### 9. Merge conflicts: a separate conflict file
- **The merge driver** (`csvh merge-driver %O %A %B %P`) tries `git merge-file` on the canonical blobs first. If that conflicts, it runs the key-aware `merge3` in L1.
- **When conflicts remain**, the driver writes:
  - the **table** (`%A`) as valid canonical csv. Conflicting cells hold *ours*, and rows with a delete/modify conflict are kept.
  - **`.csvh/conflicts/<table>.csv`**, which lists one conflict per line:

    | key cols… | `_kind` | `_column` | `_base` | `_ours` | `_theirs` | `_resolved` |
    |---|---|---|---|---|---|---|
    | 7 | cell | name | Ann | Anna | Anne | |
    | 9 | delete-modify | | | delete | keep | |
    | 12 | add-add | age | | 30 | 31 | |

  It then exits non-zero, so git marks the path as unmerged.
- **Conflict files are never committed:** `.csvh/.gitignore` contains `conflicts/`. The clean filter refuses to stage a table while its conflict file exists, so an unresolved merge can't be `git add`ed by accident.
- **Resolving:** fill in `_resolved` (a value, or `delete`/`keep`), or use `csvh resolve -t T --ours|--theirs` for all of them at once. Then `csvh resolve -t T` writes the values into the table, deletes the conflict file and runs `git add`. `csvh status` lists tables with pending conflicts.
- The `_` prefix is the same configurable prefix as `_op` in patches.

### 10. Guarding against clones without `csvh install`
git can't require a filter, so a clone without `csvh install` would commit tables unsorted, and the order-independence would be lost for everybody.
- **`csvh check [A..B]`** checks every table blob in the range: it must be canonical, have the recorded columns, unique keys and no newlines, and every manifest must match its commit: replaying it on the parent gives the recorded table. It exits non-zero on violations. `csvh install` adds it as a **pre-push hook**, and the README shows how to run it in **CI**. CI is the safeguard that also catches clones that never ran `csvh install`.
- **Warning on every csvh command:** if the repo has tables but `.git/config` lacks the csvh filter or drivers, csvh prints `warning: csvh drivers not installed in this clone; run 'csvh install'` to stderr and then continues.

### 11. Command reference
Commands that act on one table take `-t/--table` (default: the only table). Everything else is plain git (`branch`, `switch`, `commit`, `push`, `pull`, `fetch`, …).

| Group | Command | Purpose |
|---|---|---|
| setup | `csvh init` | standalone only: create `.csvh/` with its own git repo in `.csvh/git` |
| | `csvh install` | once per clone: filter, diff and merge drivers, hooks (pre-push `check`, post-checkout/post-merge for sharded tables) |
| tables | `csvh add <file> --key … [--storage file\|sharded]` | start tracking a table |
| | `csvh rm -t T` | stop tracking it (the csv stays) |
| | `csvh mv -t T <newpath>` | move or rename the working file, in one commit |
| | `csvh tables` | list tables with path, key, storage and options |
| deliveries | `csvh apply -t T --file F [--dry [--summary]] [-m]` | patch, `_op` per row; one commit |
| | `csvh insert\|update\|upsert\|delete -t T --file F [same options]` | patch with one fixed operation; `append` is an alias of `insert` |
| | `csvh snapshot -t T --file F [same options]` | replace the whole table |
| working file | `csvh status` | per table: clean or changed, pending conflicts; missing-driver warning |
| | `csvh stage -t T` | sharded only: the replacement for `git add` |
| | `csvh checkout -t T` | sharded only: rebuild the working csv from the shards |
| history | `csvh log -t T [A..B] [--patches]` | the cascade: deliveries and hand edits, with row counts |
| | `csvh diff -t T [A [B]] [--summary]` | row diff of one table (default: HEAD vs working file); `git diff` shows the same through the driver |
| | `csvh compare -t T A B` | compare two histories, see below |
| | `csvh patch show <manifest>` | rebuild a delivered patch from its commit |
| | `csvh patch derive <rev>` | a commit's effective change as a patch csv |
| | `csvh squash -t T A..B` | collapse a cascade into one patch csv |
| | `csvh check [A..B]` | blobs canonical, columns, unique keys, no newlines, manifests replay correctly |
| merging | `csvh resolve -t T [--ours\|--theirs]` | apply conflict resolutions, delete the conflict file, `git add` |
| internal | `csvh filter-clean`, `csvh diff-driver`, `csvh merge-driver` | called by git only |

**`compare`** works on the first-parent history of A and B, restricted to commits that touched the table. Each commit is mapped to a *content id*: the blob id of the table (file storage) or the tree id of its shard directory (sharded). The table's path at each commit comes from that commit's `tables.json`, so `mv` doesn't break the comparison. It reports:
- the shared prefix of identical states,
- where the histories diverge,
- states reached on both sides after the divergence,
- whether the final states are identical.

To compare with another repository, first run `git fetch <url> <branch>:refs/remotes/other/<branch>`, then `csvh compare -t T main other/main`.

## Phases
1. **Core:** `csvio` and `algebra`: key-sorted canonical form, external sort, pairing hunks into row changes, streaming apply, the patch and manifest model, squash, merge3, and the layer test. Pure library, fully unit-tested.
2. **Git integration:** `install` (drivers, hooks, missing-driver warning), `check`, `.gitattributes`, the clean filter and diff driver, `tables.json`, `add` / `rm` / `mv` / `tables`, `-t`, `status`, `diff`, `log`, `compare`, `commit -- paths`.
3. **Standalone mode** (`.csvh/git`).
4. **Deliveries:** `apply`, the row commands, `snapshot` (one commit each, `--dry`), manifests, `patch show` / `derive`, `log --patches`, `squash`; the manifest part of `check`.
5. **Merge driver:** 3-way merge by key, with a conflict format.
6. **Sharded storage**: shards, `stage`, `checkout`, and the hooks.
7. Update CLAUDE.md and README.

## Verification
- Unit tests per phase. Property tests check that a reordered table gives identical canonical bytes, that `apply(squash(ps)) == fold(apply, ps)`, and that `patch show` reproduces the received rows.
- Integration tests in a temp outer git repo: reorder → `git status` clean; `git diff` shows the row diff; a merge between two branches changing different keys succeeds; the same cell changed on both sides gives a conflict; clone + `csvh install` works.
- Large-table check: generate a table with about 10M rows, check memory stays bounded during diff and apply, and check that the repo grows only by the changed shards.

## Open questions
None at the moment.

**Settled: no migration from v1.** v1 was never released, so v2 doesn't read v1's bare `.csvh` repos. `csvh init` / `csvh add` stop with a clear error if `.csvh/HEAD` exists (a v1 repo); the fix is to remove it and add the tables again.
