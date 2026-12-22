# csvh v2 – plan

Status: complete; all open questions are settled.

## Context
v1 (commit `4e7b1da`) keeps a separate history in a bare git repo in `.csvh/`, which is gitignored. That creates two histories that drift apart. The csvh history is never shared through push and clone, the two sets of branches have no relation, and neither side can merge properly. v1 also handles only one table per directory, and the table's file name lives only in local config.

v2 changes this:
- **One history, the outer git repo.** csvh becomes a layer on top of git. It has its own git repo only when no outer repo exists.
- **Several tables per repo.** Table names and keys are part of the history.
- **Deliveries and change sets as csv tables.** Deliveries are applied as one commit each and keep their provenance without being stored again. Every commit's effective change can be shown as a change set, and the history can be viewed per row, per point in time, or as a timeline.
- **Large tables.** Streaming algorithms, and optional sharded storage.

## Glossary
| Term | Meaning |
|---|---|
| **change set** | csv format describing changes: key columns, the changed columns, optional `_op` per row |
| **delivery** | the event of applying an incoming file (`apply`, a row command, or `snapshot`) or an edit (`commit`, `group-commit`) as one commit, with provenance; a *snapshot delivery*, a *change-set delivery* or a *patch delivery* (see below) |
| **delivery record** | the small json in `.csvh/deliveries/` that makes a delivery rebuildable and holds its provenance |
| **delivered change set** | what a delivery contained, including rows that changed nothing |
| **effective change set** | what actually changed in the table between two states |
| **as-of date** | the date a delivery's data is from (`--date`); the commit's date, and `as_of` in the record |
| **plan** | a csv listing a table's history as dated entries (deliveries, commits, snapshot files); `history export` writes it, `history rebuild` builds a clone from it |
| **csvh merge** | merging a branch by replaying its deliveries and hand edits on this branch's first-parent line, in date order, before the merge commit |
| **retrospective change** | a snapshot inserted into the history before HEAD; the later commits are replayed on top of it |
| **patch delivery** | an edit of the working file delivered with `csvh commit` or `csvh group-commit`: its cell changes against its parent, replayed per cell (see 5e) |
| **group commit** | one commit holding the patch deliveries of several tables, made by `csvh group-commit`; rewrites keep it together (see 5e) |
| **hand edit** | a commit that changed a table's rows without a delivery record; read as a patch, because it states no intent (see 5e) |
| **override** | a cell or row that a replayed entry sets back or deletes, although the rewrite before it changed it (see 5e) |

Example: a supplier delivers 10,000 rows, and 40 of them differ from the table. That is one delivery. Its delivered change set has 10,000 rows, and its effective change set has 40.

**Kinds of commits.** What matters about a commit that touches a table is what it states, because that decides how it is replayed when its parent changes (5c, 5d). There are three kinds of delivery:

| kind | made by | states | replay |
|---|---|---|---|
| snapshot delivery | `snapshot --file`, `snapshot --from`, `backfill` | the whole table | its own rows |
| change-set delivery | `apply`, `insert`/`update`/`upsert`/`delete` | rows as the source sent them, rows that change nothing included | its delivered change set again, with the strict key checks |
| patch delivery | `commit`, `group-commit` | cells, each with its old value | per cell, as a 3-way merge |

Commits without a delivery record either change no rows or are read as patches:

| commit | rows | replay |
|---|---|---|
| `create` | none (an empty commit) | not in plans; stays where it is |
| `mv`, `upgrade` | unchanged | carried forward |
| hand edit | changed | per cell, like a patch |
| merge commit that changes a table (only a plain `git merge` of branches with hand edits only; after `csvh merge` it changes no table) | changed | per cell, compared with its first parent |
| unrelated commits, rebuild-record commits | none of the table's | carried forward |

So replay knows three meanings: the whole state, rows, and cells. Patches can't become change sets or the reverse: a change set repeats whole rows, no-op rows included, checked by key; a patch states only changed cells, checked by their old values.

## Decisions

### 1. History lives in git (option A)
- **Inside a git repo:** each table is a normal tracked file, and csvh hooks into git through `.gitattributes`:
  - a **clean filter**, `csvh filter-clean`, stores the canonical form. An edit that only reorders rows or columns is then "no change" to git itself (`git status` and `git diff` stay quiet). The filter **never fails**: git also runs it for `git status`, and a failing filter marked `required` would make `git status` die while a table is half-edited. Invalid data (duplicate keys, wrong columns) passes through unchanged with a warning, and the **pre-commit hook** refuses the commit (see 10).
  - `csvh install` also sets `filter.csvh.smudge = cat` and `filter.csvh.required = true`. Without an explicit smudge command, a required filter makes git unable to check the file out.
  - a **diff driver** makes `git diff` / `git log -p` show row and cell diffs instead of line diffs.
  - a **merge driver** merges by key: a 3-way merge per key and column, with conflicts reported per cell.
- `.gitattributes` is versioned. The driver definitions belong in `.git/config`, so every clone runs `csvh install` once.
- **Branching, log, push and clone are plain git.** csvh does not wrap them, apart from table-aware views such as `csvh log -t T` (see 11).
- **Standalone (no outer repo):** `csvh init` creates the git dir at `.csvh/git` (`GIT_DIR=.csvh/git`, worktree = root). Everything else behaves identically. Plain `git` doesn't find this repository, so **`csvh git <args>`** runs git on it (commit, branch, switch, log, push, …); it works in both modes. Inside a git work tree, `csvh init` creates no git dir: it prepares `.csvh/` at the top level (`.csvh/.gitignore` and `.csvh/inbox/`, committed with the first `csvh create`) and runs `csvh install`, so incoming files have their ignored place before the first table exists. Running it again only adds what is missing. Commands find the closest repository above the current directory: a standalone root (`.csvh/git`) or a git work tree, whichever comes first.

### 2. `.csvh/` is a tracked directory of metadata
- **Location.** There is one `.csvh/` per repository, at the root of the work tree: the outer repo's top level, or the directory where `csvh init` ran in standalone mode. csvh finds it by walking up from the current directory.
- **Working files.** A table's working csv sits wherever the user keeps it inside the work tree. Its path is recorded in `tables.json`, relative to the root.
  - `file` storage: the working csv *is* the tracked file. Its blob holds the canonical form, through the clean filter. Editors and other tools change it in place, in the user's order; deliveries rewrite it in canonical order. A `git checkout` writes the canonical order back.
  - `sharded` storage: the working csv is at the same path but gitignored. Shards are the tracked form, and csvh writes the working csv from them.

```
.csvh/
  tables.json                         # edition (see 13); name -> {path, key, storage, keep_originals}
  deliveries/<table>/<ts>-<hash>-<label>.json      # delivery records (see 5)
  deliveries/<table>/<ts>-<hash>-<label>.keys.csv  # key set, only for partial deliveries
  originals/<table>/...               # only if keep_originals
  rebuilds/<time>-<old tip>.json      # rebuild records, with the plan used (see 5c)
  data/<table>/<shard>.csv            # only for storage = sharded
  .gitignore                          # lists the four untracked folders below
  conflicts/                          # untracked: pending merge conflicts (see 9)
  inbox/  inbox/applied/              # untracked: incoming delivery files (see 12)
  out/                                # untracked: files written by -o (see 12)
  git/                                # untracked, only standalone: the git dir
```
- Table names are recorded in history, which fixes v1's local-only file name.
- `csvh mv <table> <newpath>` renames the file and updates `tables.json` in one commit.
- Table commands are listed in section 11. Commands that act on one table take `-t/--table`, which defaults to the only table.

### 3. Canonical form, sorted by key
- Columns are sorted by name. Rows are sorted by the key tuple, and by the full row when the table has no key. Keys are unique, so the order is still fully deterministic.
- This replaces v1's sort by full row. A row with a given key stays in place across versions, which allows merge-joins and gives git good deltas.
- The key is fixed (see 4b). Changing it would re-sort the table and needs the future history-rewrite feature.

### 4. Streaming core, so large tables work
- Deliveries, `check`, `trace` and `timeline` are merge-joins over key-sorted streams and use constant memory.
- The working files are not sorted. csvh canonicalizes them with an external sort: sorted runs in temp files, then `heapq.merge`. Below a size threshold it sorts in memory.
- Key uniqueness is checked during the same pass.

### 4a. Use git's own diff where possible
Canonical blobs are sorted by key, so git's line diff of two canonical blobs is already aligned by key. csvh uses git for diffing and adds only the step that interprets rows:
- **Skip by hash.** Tables and shards with the same blob id are equal, and git's tree diff (`git diff --raw A B -- <paths>`) finds changed tables and shards without reading any contents. With sharded storage only the changed shards are diffed at all.
- **Line diff → row diff.** For changed blobs, run `git diff -U0` (one batched call), then pair `-`/`+` lines by key: `~` changed, or only `-` / only `+`. The pairing is a pure function in layer 1 that takes line hunks as input and knows nothing about git.
- **Decision: no fallbacks for now.** The cases below are errors (see 4b). The streaming merge-join (layer 1) stays only for deliveries, `check`, `trace` and `timeline`. The cases were: when the header differs (every line changes), the key differs, a blob is over `core.bigFileThreshold` (git treats it as binary), there is no git (diffing two plain files), or the hunks cut through multi-line quoted fields.
- **Merging:** first try `git merge-file` on the canonical blobs. Its clean results are taken as they are. On a conflict, the key-aware 3-way merge in layer 1 decides. git also reports changes to adjacent rows as a conflict, and the key-aware merge often resolves those.

### 4b. Constants (fixed at creation; changing one is an error for now)
A later "rewrite history" feature can copy the history, change a constant, and replay everything; `history rebuild` (5c) is its first step. Until then:

| Scope | Constant | Why it's fixed |
|---|---|---|
| repo | edition (canonical form and on-disk layout, see 13) | every blob depends on it; changed only by `csvh upgrade` |
| repo | location of `.csvh/` (root of the work tree) | anchor for all paths |
| table | name (identity in `tables.json`, delivery records, shard dirs) | referenced throughout history |
| table | key columns | defines the canonical row order, matching, merge and change sets |
| table | storage mode (`file` / `sharded`) | changes how the table is laid out in history |
| table | shard count and hash function (sharded) | changing them moves every row |
| table | column set | a header change makes every line differ in git's diff |

These can be changed in an ordinary commit: path (`csvh mv`), `keep_originals`, and of course the rows.

**Creating a table defines it; deliveries fill it.** `csvh create <path> --key … (--columns a,b,c | --like F)` fixes the constants above and nothing else: it registers the table, writes the file with only its header (in canonical column order), and commits that, so a new table is empty. `--like F` takes the columns from the header of F and ignores its rows (`--encoding` applies to F). `<path>` must not exist yet; to put a csv that is already there under csvh, move it away, create the table at its path and deliver the file as a snapshot. All rows then arrive by deliveries, the first one included, typically `snapshot`, so every state of the table has a record with provenance, hash and as-of date, and every one of them can be re-dated or moved by `history rebuild`. `create` has no `--date`: a commit in which the table holds no rows, before and after, and that adds no delivery record doesn't count for the table's dates (see 5c).

Fallback cases that are now errors:
- no git repo (standalone mode creates one anyway),
- a key change,
- a column change,
- a blob over `core.bigFileThreshold` in `file` storage (use `sharded` instead),
- a newline inside a cell value, which csvh rejects in tables and deliveries so that one row is always one line.

Merges: if `git merge-file` reports a conflict, the key-aware 3-way merge decides (layer 1). Only real per-cell conflicts are reported.

### 5. Deliveries
There are three kinds of delivery. All of them read a csv file (`--file F`, or `--file -` for stdin, in which case provenance records `stdin`). The command states the intent; the file content never has to be interpreted.

| Command | File content | Meaning |
|---|---|---|
| `csvh apply -t T --file F` | change set: key columns, some other columns, optional `_op` per row | change-set delivery with mixed operations |
| `csvh insert\|update\|upsert\|delete -t T --file F` | change set without `_op` | change-set delivery with one operation for every row |
| `csvh snapshot -t T --file F` | exactly the table's columns, no `_op` | snapshot delivery: replace the whole table |

**Change set format.** A change set has the key columns, the columns it changes (a column that isn't in the file is left untouched), and an optional `_op` column:
- `upsert` (the default): insert or update.
- `insert`: fails if the key exists. `append` is an alias of the `insert` command. Physical row order means nothing in history, so "at the end" has no meaning there. v1's deferred key check is dropped, because a change set with duplicate keys is invalid.
- `update`: fails if the key is missing; only the change set's columns change.
- `delete`: only the key columns are needed.

The row commands reject a file with an `_op` column; mixed operations belong in `apply`. A table that has a column named `_op` takes only the row commands, which treat `_op` as an ordinary column; `apply` refuses it.

**Snapshot delivery.** The file becomes the new table: rows that aren't in it are deleted, and the others are inserted or updated. It must have exactly the table's column set (columns are fixed, and with a missing column it would be unclear whether to keep or clear its values), unique keys, and no `_op` column. Full extracts from a source are delivered this way, so that rows the source dropped are removed.

**Snapshot of another state: `csvh snapshot -t T --from REV`.** The table's state at REV (another branch, a tag, a fetched copy) becomes a snapshot delivery on the current branch, dated now unless `--date` is given. It takes REV's end state only, not its history: the commit has one parent, and REV's deliveries don't come along, which is the difference from `csvh merge` (5d). A second parent would make git, and a later merge, regard REV as merged.
- The table must exist at REV with the same constants (key, columns); its path may differ. The delivered bytes are REV's canonical blob, so the record's hash is that blob's sha256.
- Provenance: the file name is `<REV>:<path>`, the label defaults to REV, and the record gets the optional field `"from": "<commit id>"`. Older csvh ignores the field, like `as_of`, so it needs no new edition (see 13).
- The commit message is `snapshot <table> from <REV>: <summary>` (or `-m`), followed by the git trailer `Snapshot-From: <commit id> (<REV>)`, so `git log` shows the provenance too (`git log --format='%h %(trailers:key=Snapshot-From)'`). The graph doesn't.
- `log` shows it as `delivery <id>, from <REV>@<commit>`, from the record. `check` verifies the record: if the `from` commit is in the repository, the table's blob there must have the recorded hash.
- `--file` and `--from` exclude each other; `--encoding` doesn't apply.

**Rules for every delivery.**
- **Exactly one commit.** It contains the table change and the delivery record and nothing else (`git commit -- <paths>`, so anything else you have staged is left alone). Without `-m` the message is generated, e.g. `upsert supplier.csv: +12 -0 ~40`. Because each commit holds one delivery, every delivered change set can be rebuilt from the table state of its own commit. Two deliveries in one commit could touch the same keys, and then the first one could no longer be rebuilt. The one exception is a group commit of `csvh group-commit` (5e): patches of different tables, which can't touch each other's keys.
- **A clean table is required:** the working file has to equal HEAD. Otherwise an edit and a delivery would end up mixed in one commit, and `check` couldn't explain the commit. Deliver edits first (`csvh commit`, see 5e) or discard them.
- **`--dry`** runs all checks: the file format, the key rules (`insert`/`update`), the fixed properties and the clean table. It then prints what would happen, as the row diff (`+`/`-`/`~` with per-cell old → new) followed by the summary line the commit message would carry. It writes nothing: no table change, no delivery record, no commit. The exit code is the one the real run would return, so `--dry` can validate a delivery in scripts or CI. `--dry --summary` prints only the summary line, which is useful for large deliveries.
- **A delivery that changes nothing** (e.g. an identical full copy) still makes its commit, which holds only the delivery record. `log`, `trace` and `timeline` list it, so the arrival is visible (`+0 -0 ~0`).
- **Not during a merge:** a table with unresolved conflicts (`.csvh/conflicts/<table>.csv`) takes no deliveries.
- **Atomic:** if writing or committing fails, the working file, the record files and the index are restored.
- **Edits are deliveries too.** You edit the csv and deliver the edit with `csvh commit -t T`, a patch delivery (see 5e). A plain `git commit` of a changed table is refused by the pre-commit hook. A commit that gets past it (`--no-verify`, a clone without hooks) is a hand edit: it has no delivery record, its effective change set is available like any other commit's, and it is read as a patch.

**A delivery record instead of a stored copy.** Every delivered change set is fully determined by the table state of its own commit plus a small delivery record:
- **Change-set delivery:** the delivered rows equal the resulting table restricted to the delivery's keys and columns. The record stores the command (`apply` or the row operation), the column list, the key set (`all`, or a `.keys.csv`), the `_op` per key where it varies, and the deleted keys.
- **Snapshot delivery:** the resulting table *is* the delivered file. The record stores only `snapshot`; the deleted keys follow from the parent commit.
- **Always:** provenance, i.e. the hash of the original bytes, file name, delivery time, an optional label, and the encoding when it isn't UTF-8 (see 5b).

A full copy delivered as an upsert or a snapshot costs only the delivery record. `csvh delivery show <id>` rebuilds the delivered change set from the commit that applied it. `keep_originals = true` also stores the original bytes, for strict audits.

**Delivery record names.** Names look like `<UTC timestamp>-<first 6 hex of the sha256 of the original bytes>-<label>`, e.g. `20261212T153000Z-3fa9c1-supplier.json`. The `<id>` used by commands is this name without `.json`; any unique prefix works. Deliveries on parallel branches can't collide, and sorting by name gives the order they arrived in. The order of the history itself always comes from the commits, not from the names.

### 5a. Views of the history
| View | Command | Output |
|---|---|---|
| table state | `csvh show -t T REV\|--at DATE` | the table at that state, canonical csv on stdout (both storage modes; `--at` takes the last commit on the first-parent line that changed the table and is at or before DATE, see 5c) |
| commits | `csvh log -t T [A..B] [--changes] [--head N] [--order desc\|asc]` | one line per commit that touched the table: delivery (with id and command), `create` (the table appears without rows) or hand edit, row counts. `--changes` also prints each commit's effective change set. Newest first (`--order`) |
| difference | `csvh diff -t T [A [B]] [--summary] [--format text\|csv\|json\|table]` | default HEAD vs working file. `text`: `+`/`-`/`~` with per-cell old → new. `csv`: the effective change set. `json`: the same as structured data. `table`: a table of differences (see below) |
| delivery | `csvh delivery show <id>` | the delivered change set, rebuilt |
| row history | `csvh trace -t T --key VALUE… \| --file keys.csv [A..B] [--head N] [--order desc\|asc]` | for each given key, one line per version: commit, date, delivery, `_op`, changed cells. `--key` names one row and repeats; a composite key is given as its values in key order, written as a csv line (`--key 'ZH;A-100'`). `--file` is a csv with the key columns, `-` for stdin. Both can be combined. Newest first (`--order`). `--format text\|csv\|json\|table`; `csv` and `json` have `_commit`, `_date`, `_delivery`, `_op` and the full row, `table` is a table of differences (see below) |
| timeline | `csvh timeline -t T [A..B]` | the whole history as one csv: one row per row version with the table's columns plus `_valid_from`, `_valid_to` (commit dates; empty `_valid_to` = still current), `_from_commit`, `_to_commit`, `_delivery` (type 2 slowly changing dimension). With a range `A..B`, the row versions that exist at `A` start at `A` |
| comparison | `csvh compare -t T A B` | how two histories relate (see 11) |

**Effective change sets are exact.** `_op` is `insert`, `update` or `delete`, never `upsert`. Inserted and updated keys carry their full new row (a csv can't mark single cells as unchanged), and deleted keys carry only the key. Applying it with `csvh apply` on the start state reproduces the end state, and the strict checks catch a wrong start state. The net change over a range is simply the diff between its end states, so no separate squash command is needed.

**A table of differences** is the `table` format of `diff` and `trace`: one aligned row per row change, for reading in a terminal. Its columns are `_op` and the table's columns; `trace` puts `_commit` (short), `_date` and `_delivery` in front. An inserted row shows its new values and a deleted row its old ones. An updated row shows its key, `old -> new` in the cells that changed (an empty value written `''`), and leaves the unchanged cells empty. On a terminal each row has the colour of its operation, as in `text`. `diff --summary` prints the same line in `table` as in `text`.

**`--head N` limits `log` and `trace` to their latest N entries** (commits for `log`, row changes for `trace`), so a long history doesn't flood the terminal, whatever `--order` is. In the `text` and `table` formats the default is `git config csvh.head` (a count or `all`; see 12), else 27, and when entries are left out a last line says how many: `… 112 older commits not shown (--head all shows them)`. `csv` and `json` are for further processing and give everything unless `--head` is given. `--head all` gives everything; `--head 0` gives no entries (in text, only the line saying how many were left out). `log` computes row counts and changes only for the commits it shows.

**`--order desc|asc` orders `log` and `trace`** newest first (`desc`, the default) or oldest first (`asc`). It applies to every format. `--head N` still picks the latest N entries, whichever way they are printed, and the line saying how many were left out stays last. In `trace`, the changes of one commit keep their key order either way.

**`trace` and `timeline` walk the first-parent history** with one merge-join per commit over key-sorted states. Commits whose content id didn't change are skipped, and with sharded storage only the changed shards are read. A commit that removes the table file ends all its row versions. Merge commits are never deliveries, even when the merged branch added delivery records; `csvh merge` (5d) puts the merged branch's deliveries on the first-parent line instead. The extra columns start with `_`; a table that already has one of these columns can't have a timeline.

### 5b. Encoding of incoming files
csvh stores and writes UTF-8 only: the canonical form, conflict files, views and `-o` files. Files that come from outside may be in another encoding, typically cp1252 or Latin-1 from Windows exports. Converting them by hand loses provenance, because the delivery record would hash the converted file instead of the one that arrived. So every command that reads a file the user supplies takes **`--encoding ENC`**, which decodes the file on input. The encoding never reaches history: rows are stored in UTF-8, as always.

- **Where:** `apply`, the row commands, `snapshot`, `trace --file`, and `create --like`. Commands that only read files csvh wrote (`resolve`, the drivers, the clean filter) don't take it.
- **Values:** any codec name Python knows (`cp1252`, `latin-1`, `iso8859-15`, `utf-16`, …). An unknown name is a usage error (exit code 2). Names are normalized with `codecs.lookup`, so `latin1`, `latin-1` and `ISO-8859-1` are the same. The default is `utf-8`, which accepts a leading BOM as today.
- **No guessing.** Without `--encoding`, a file that isn't valid UTF-8 is an error that names the position and the fix: `supplier.csv: not valid UTF-8 at byte 1234 (line 57); pass --encoding, e.g. --encoding cp1252`. csvh never detects encodings automatically, because cp1252, Latin-1 and Latin-9 can't be told apart reliably.
- **Warnings against a wrong choice.** Single-byte encodings decode any bytes, so a wrong `--encoding` gives mojibake instead of an error. csvh warns, and still continues, in two cases:
  - The file is valid UTF-8 and contains non-ASCII bytes: `warning: supplier.csv is valid UTF-8; --encoding cp1252 is probably wrong`.
  - With `latin-1`, the file contains bytes 0x80–0x9F. They are control characters in Latin-1 but `€`, `‚`, `"` and similar in cp1252: `warning: supplier.csv has bytes 0x80-0x9F, which latin-1 decodes as control characters; did you mean --encoding cp1252?`.
  - `--dry` shows the decoded values, so a delivery can be checked before it is committed.
- **Provenance.** The delivery record hashes the bytes as they arrived, not their UTF-8 form. `keep_originals` stores those original bytes, so `check` verifies the true original against the recorded hash. The record gets an optional `"encoding"` field in its provenance, written only when the encoding isn't `utf-8`. Older csvh ignores the field and still rebuilds and checks the delivery correctly, because `delivery show` and `check` work from the committed table state and never re-decode the file. So the field needs no new edition (see 13).
- **Not planned for now:** a per-table default encoding in `tables.json`. It is a new option that changes how files are read, so it would need a new edition (see 13), and typing `--encoding` with each delivery is enough for now.

**Layers.** `csvio` decodes: `read_csv_bytes`, `read_csv_path` and a new `decode(data, encoding, source)` take the encoding, raise `CsvFormatError` with byte offset and line, and return the warnings described above. `domain.deliveries.prepare` passes the encoding through, uses `csvio.decode` instead of its own `_decode`, and puts it into `Provenance`. `workflows` and `entry` add the option and print the warnings. `algebra.Provenance` gets `encoding: str = "utf-8"`, and its json leaves out the default.

**Tests:** a cp1252 fixture with `ä`, `é`, `ß` and `€`, delivered with `--encoding cp1252`, gives the right UTF-8 rows, and the record holds the hash of the cp1252 bytes and `"encoding": "cp1252"`; with `keep_originals`, `check` passes on the stored cp1252 bytes. The same file without `--encoding` fails with the byte and line. Both warnings fire. A record without `encoding` still reads as `utf-8`.

### 5c. Dated deliveries and retrospective changes
Snapshots often exist before csvh is used, or turn up late: extracts whose creation dates and order are known. csvh builds a history from them, and inserts late ones at their place in time, so that `show --at`, `trace` and `timeline` give the dates the data is from and not the day of the import.

**Retrospective changes are always snapshots** (for now). The history they are inserted into may contain anything: deliveries of every kind, hand edits, and unrelated work in the same repository.

**Dates.**
- Every delivery takes **`--date DATE`** (ISO 8601 date or date-time; without a zone, UTC). It sets the commit's author and committer date, which all views use.
- The date is stored in the record's provenance as **`as_of`**. `delivered_at` stays the real time of the import, so the record tells both when the data is from and when it arrived. Older csvh ignores the field and still rebuilds and checks the delivery, so, like `encoding`, it needs no new edition (see 13).
- With `as_of`, the **record name** starts with `as_of` instead of `delivered_at`. A batch writes many records in the same second, and an unchanged extract has the same hash at two dates; with `as_of` the names sort in the table's commit order. A name that exists already gets a suffix (`-2`, …), as before.
- **Dates increase per table.** `--date` must not lie before the date of the table's last commit on the first-parent line (the last one that changed it or added one of its records); unrelated commits don't count, and neither do **empty commits** of the table: commits in which it holds no rows before and after and that add none of its records, such as its `create`. So a table created today can be filled with extracts from 2024, and `show --at` before the first delivery finds no table. A table's history can therefore be built with past dates on top of newer unrelated work, without rewriting anything. An earlier date is the job of `backfill` or `history rebuild` (below), and the error says so. A date in the future is an error.
- **`show --at DATE`** takes the table's last commit at or before DATE among the commits that changed the table, not among all commits, because unrelated commits may carry any date. Its result is the same as before for histories without dated deliveries.

**The history as a plan file.** `csvh history export [-t T]` writes, for each table, one row per first-parent commit that changed the table or added one of its delivery records:
```
date;table;source;action;label
2024-01-31;products;delivery:20240131T000000Z-3fa9c1-erp;keep;erp
2024-02-29;products;delivery:20240229T000000Z-77d0e2-erp;keep;erp
2024-03-15;products;commit:a1b2c3d;keep;
```
- `date`: the commit date. `label`: the delivery's label.
- `action`: what happens to the entry. Every row states it, so the plan says explicitly what becomes of each of the table's commits; `export` writes `keep` everywhere:

  | `action` | allowed on | meaning |
  |---|---|---|
  | `keep` | `delivery:`, `commit:` | replay by its kind (step 4) at the row's date; a changed date moves it |
  | `patch` | `delivery:` | replay as a patch: its effective change set, merged per cell (see 5e) |
  | `snapshot` | `delivery:` of a snapshot | replay as a snapshot, confirmed; needed only for a derived snapshot with overrides (see 5e) |
  | `drop` | `delivery:` | remove the delivery and its record from the history |
  | `new` | file rows | insert the file as a snapshot |

  An empty or unknown action, or one not allowed on its row, is an error. `commit:` rows take only `keep` for now. Moving stays implicit in the date: a `move` action would only repeat it, and `--dry` reports `moved`.
- `source`:
  - `delivery:<id>`: an existing delivery. Its content comes from history (`delivery show`), so no original file is needed, and it keeps its command.
  - `commit:<sha>`: a commit that changed the table's rows without a delivery: a hand edit or a merge. Empty commits (the table's `create`) are left out; a rebuild keeps them where they are, and nothing can be placed before the table's creation.
  - a file path, relative to the plan file: a new snapshot. `export` never writes this form.
- Rows are ordered by `date` within each table; rows of one table with the same date keep their order in the file. The order between tables doesn't matter, because a plan orders only each table's own commits.
- `export` writes the tables grouped by name, each in commit order. That is date order whenever the table's dates increase, which `--date` ensures. A table whose old commits carry decreasing dates (e.g. after a rebase) would be reordered by a rebuild; `rebuild --dry` shows it.
- Optional `encoding` column, for file sources. A `kind` column is reserved for change-set files later and is an error for now, as is any other unknown column.

**`csvh history rebuild --plan P --clone DIR [--dry]`** builds the history the plan describes, in a new clone; the repository it runs in is never changed. In the plan you can move or re-date a delivery (change its `date`), drop one (`action` = `drop`), replay one as a patch (`patch`), or add snapshot files (`new`).
1. **Check the plan first**:
   - every row has a valid `action` (above);
   - **every commit is accounted for:** for each table in the plan, every commit that `export` would write for it has its row. A missing row is an error that names the commit (`delivery:20240229T000000Z-77d0e2-erp is not in the plan; set its action to drop to remove it`), so deleting a line can't drop a delivery by accident;
   - every file source exists; its content is checked like a `snapshot` delivery (format, encoding, columns, unique keys) when it is replayed, and a failure then removes DIR again, so nothing is left behind;
   - every `delivery:` id exists on the first-parent line of HEAD;
   - every `commit:` row keeps its date and the action `keep`. Such commits may carry other work, so they stay where they are; moving or dropping them comes later;
   - each table exists at the date of its entries, and two entries of one table on the same date and source are not allowed twice.
2. **Order.** A plan orders only the table's own commits. A new or moved entry is placed directly before the table's next commit with a later date, or at the tip if there is none. Commits that are not in the plan (unrelated work, other tables) keep their place.
3. **Find the start point**: the first commit where the new sequence differs from the current one. Everything before it is reused unchanged, with the same hashes. Because entries go directly before the table's next commit, only the commits from there on are rewritten.
4. **Replay from there**, one commit after another. For each commit, the table's content is computed:

| Commit | New content of the table |
|---|---|
| snapshot (file or `delivery:`) | the snapshot's rows |
| change-set delivery | its **delivered** change set applied to the new parent, with its command and the strict checks (an `insert` of an existing key fails) |
| patch delivery, or hand edit | 3-way merge by key: base = its old parent, ours = its new parent, theirs = the commit. Only the cells it changed carry over |
| delivery with `action` = `patch` in the plan | the same, as a patch (see 5e) |
| delivery with `action` = `drop` | not replayed: the commit is left out, and its record with it |
| merge commit that changed the table | like a hand edit: what it changed compared with its first parent is merged per cell. Its other parents stay as they are; only the first-parent line is rewritten |
| anything else | the parent's content, carried forward |

   From the first snapshot after the last change, the table's content is the same as before, and only the record files differ.
5. **Write each new commit** from its old tree, with the table's paths (the file, or the shards) and its records in `.csvh/deliveries/<table>/` replaced. Message, author and both dates are kept; moved deliveries and new entries get their plan date. A moved delivery keeps its record, with `as_of` set to the new date and the name following it; `delivered_at` and the hash stay. A dropped delivery's record is gone. Signatures are lost, because the commits are new.
6. **Write the clone**: `git clone --local --no-checkout` into DIR, which must not exist yet (objects are hardlinked where possible, else copied). All new objects are written in the clone, so the repository itself doesn't change at all. Then set the current branch to the rebuilt tip there, check it out, and run `csvh install` (a fresh clone has no drivers; without the clean filter its next commit would store an unsorted table). On any failure DIR is removed. `--dry` works in a temporary clone and removes it. In standalone mode the clone is standalone as well (`DIR/.csvh/git`). Other branches and tags in the clone still point at the old commits. A detached HEAD is refused.
7. **Messages** of kept and moved commits stay as they were, also where the row counts in a generated message no longer match; `log` computes the counts itself. New snapshots get the generated message, and the identity git would use now, dated with the plan date.

8. **Rebuild record.** Every rebuild that writes a clone ends with one more commit, `csvh: rebuild record`, on top of the rebuilt tip. It adds `.csvh/rebuilds/<rebuilt_at>-<old tip, 10 hex>.json` and, next to it, the plan as it was used (`….plan.csv`, byte for byte). The new history therefore says that it was rewritten, from what, and how. The record:
   ```
   {
     "command": "history rebuild",            // or "backfill"
     "csvh": "<version>",                      // as csvh --version prints it
     "rebuilt_at": "2026-12-16T14:02:11Z",     // real time, like delivered_at
     "branch": "main",
     "old_tip": "<sha>",                       // HEAD of the repository it ran in
     "base": "<sha>",                          // last commit kept unchanged; null if none
     "tip": "<sha>",                           // the rebuilt tip: the record commit's parent
     "plan": {"file": "plan.csv", "sha256": "…"},
     "entries": [                              // the report: one per changed entry
       {"table": "prices", "date": "2026-03-15T00:00:00Z", "source": "2026-03-15.csv",
        "action": "new", "sha256": "…"},
       {"table": "prices", "date": "2026-04-28T00:00:00Z",
        "source": "delivery:20260428T000000Z-de1cd0-erp", "action": "redated",
        "was": "delivery:20260430T000000Z-de1cd0-erp"}
     ],
     "commits": [                              // every rewritten first-parent commit
       {"old": "<sha>", "new": "<sha>", "signed": true},
       {"old": "<sha>", "new": null},          // a dropped delivery
       {"old": null, "new": "<sha>"}           // an inserted snapshot
     ]
   }
   ```
   - For `backfill --clone`, the plan file is the plan the backfill built and rebuilt: the exported history plus the manifest's new entries, with file sources relative to the manifest.
   - `commits` maps old ids to new ones, so references to old commits (tickets, other branches, the signatures lost in step 5) can be followed into the new history. `signed` says the old commit carried a signature, which can still be checked on the old commit where it is kept.
   - The clone also gets the ref `refs/csvh/rebuilt/<old tip, 10 hex>` on the old tip, so the old commits stay reachable there. It is a local ref: `git push` doesn't send it, and the record doesn't depend on it.
   - The record commit touches no table and no delivery record, so it is an unrelated commit for every table's dates and views; its date is now. A later rebuild of the clone carries it forward like any other unrelated commit, so records accumulate, oldest first.
   - `--dry` and a failed rebuild write no record, and neither does a rebuild that changes nothing (its clone is the unchanged history).
   - **`check`** verifies each record that a commit adds. The plan file must match its hash. If the record commit's parent is still the record's `tip`, `base` and every `new` commit must be on the record commit's first-parent line, and, if `old_tip` is present in the repository, `base` and every `old` commit on the old tip's first-parent line. If the parent is no longer `tip`, the record commit was rewritten since, and only a later rebuild may have done that: a later record on the same line must map an old commit to the record commit. A rewrite with plain git (rebase, amend) is thus reported. Records are never changed: a commit that modifies or deletes a file in `.csvh/rebuilds/` is an error as well.
   - **`csvh history rebuilds [--format text|json]`** lists the records on the current branch: date, command, old tip, base, number of rewritten commits and the changed entries.
   - `.csvh/rebuilds/` is tracked, like the delivery records. Older csvh ignores the folder and the commit, so this needs no new edition (see 13).

**Failure** aborts the whole rebuild and names the commit, the delivery, the key and the reason, e.g. `cannot rebuild: insert 20240712T000000Z-1c2d3e-erp at a1b2c3d: key B already exists`. With only snapshots added or moved, the replay of snapshots and hand edits rarely fails; strict change-set deliveries and per-cell conflicts in hand edits can. Resolving single rows comes later.

`--dry` runs the whole replay without writing anything, and prints the start point, one line per changed entry with its action and effect (`+a -d ~u`, or `moved`/`dropped`/`new`), one line per replayed entry with overrides (see 5e), the number of rewritten commits, and the failures.

**`csvh backfill --manifest M [-t T] [--clone DIR] [--dry]`** adds snapshots to the current history; the history stays as it is otherwise. The manifest is a plan with file sources only: the columns `date` and `file`, and optionally `table`, `label` and `encoding`, in csvh's dialect (`;`). Without a `table` column, entries go to the `-t` table (default: the only one). Two entries for one table on the same date are an error.
- An entry whose hash and `as_of` are already among the table's deliveries is skipped and reported as already applied. A manifest can therefore keep growing and be run again. A different file for an `as_of` that already has a delivery of the table is an error, so a corrected extract isn't silently added as a second state for the same date.
- **All entries after the table's last commit:** they are appended in place, one dated snapshot delivery per entry, in date order. All files are checked first; if a commit fails anyway, the earlier ones stay, and running the manifest again continues.
- **Any entry before the table's last commit:** `--clone DIR` is required. The manifest is merged into the exported plan, its entries with the action `new`, and rebuilt as above.

**Building a history from scratch.** `create` defines the empty table, and `backfill` delivers all extracts, the first one included, in place, also in a repository with newer unrelated work:
```
csvh create products.csv --key id --like extracts/2024-01.csv
csvh backfill --manifest history.csv -t products
```

**Pushing.** Rebuilding gives every commit from the start point on a new hash, including unrelated commits by others. Replacing the shared history with the clone means a force push, and everyone else has to reset onto it. If retrospective changes are frequent after pushing, keep the table out of the shared repository and use standalone mode for it, so only its own history is rewritten.

**Later:** rebuilding in place (with guards against rewriting what other refs contain, a backup ref, and a compare-and-swap of HEAD), change-set files in plans, moving and dropping hand edits, and the rewrite of a table's constants (see 4b), which is a rebuild with a transformation of every state.

**Layers.**
- `algebra`: replaying a delivered change set on another base, and the 3-way merge of one commit's change; both build on the existing apply and merge. The plan model (entries, ordering, comparison with the current history) is pure.
- `gitx`: rewriting commits without a working tree: a temporary index (`GIT_INDEX_FILE`), `read-tree`, `update-index --index-info`, `write-tree`, `commit-tree` with the dates in the environment; and the local clone.
- `domain`: exporting the plan, the rebuild engine (start point, replay, records).
- `workflows` / `entry`: `--date`, `backfill`, `history export`, `history rebuild`.

**Tests.**
- An export followed by a rebuild without changes gives identical commits.
- Any reordering of a plan made only of snapshots succeeds, and gives the same trees as loading the snapshots in date order.
- A shuffled manifest, also split into several runs of `backfill`, gives the same history as one run in date order; a second run skips every entry.
- In a repository with unrelated commits, other tables, change-set deliveries and hand edits: the unrelated content is unchanged in every rebuilt commit; `delivery show` gives the same rows for every delivery that was neither moved nor dropped; `check` passes in the clone; `--at` finds the inserted snapshot.
- Replay failures (an `insert` hitting a key from the inserted snapshot, a per-cell conflict in a hand edit) abort without creating DIR.
- A plan with a delivery's row deleted is refused and names the delivery; with its action `drop`, the delivery and its record are gone from the clone. An empty or unknown action, `drop` on a `commit:` row, and `new` on a `delivery:` row are refused.

### 5d. Merging branches with deliveries (`csvh merge`)
A plain `git merge` combines two tables cell by cell (see 9). For hand edits that is right. For deliveries it is not:
- the merged branch's deliveries are not on the first-parent line, so `log`, `trace`, `timeline`, `delivery list` and `history export` attribute their rows to one anonymous merge commit (see 5a);
- their dates are not checked: a branch with a delivery from March, merged after June, adds March data in June without a rebuild, and `show --at` in April doesn't see it (see 5c);
- their strict checks are not applied: an `insert` on the branch of a key the other side added as well is merged per cell instead of failing.

**A branch with only edits is rebased.** When every delivery a branch adds since the fork point is a patch (5e: `csvh commit`, `csvh group-commit`), a plain `git rebase` onto the target branch replays it the way a patch is replayed: commit by commit, each table merged per cell by the csvh merge driver (9), a cell changed on both sides stopping the rebase with the usual conflict file (`csvh resolve`, then `git rebase --continue`; in a rebase `_ours` is the target branch, `_theirs` the commit being replayed). The target then takes the branch fast-forward (`git merge --ff-only`). Each edit stays its own patch delivery on the first-parent line; nothing on the target is rewritten. A rebased patch is dated by its new commit, the time of the rebase, so the dates stay in order; its record keeps its name, the time of the edit. `check` accepts the result: a patch's delivered change set is its commit against its parent, whatever that parent is. A branch with deliveries of files (snapshots, change sets) is not rebased: a rebase would merge them per cell instead of replaying their rows or their strict checks, and `check` would report the snapshots whose rows no longer match. It is merged with `csvh merge`. The merge guard says which applies: on a plain `git merge` of a branch whose missing deliveries are all patches, its message points to the rebase.

**A merge is the union of two plans.** The other branch's own entries (its deliveries and its hand edits since the fork point) are merged into this branch's plan by date and replayed the way `history rebuild` replays (5c, step 4): deliveries with their delivered change set, their command and the strict checks, hand edits per cell. The result is a history in which every delivery, from either branch, is a delivery on the first-parent line, in date order.

**`csvh merge REV [--clone DIR] [--dry] [-m MSG]`**
1. **Check first.** A branch must be checked out and the tracked files must be clean (as for `git merge`); no merge may be in progress and no table may have pending conflicts. The fork point is `git merge-base HEAD REV`; without one the histories are unrelated, which is an error.
   - REV is already contained in HEAD: nothing to do.
   - HEAD is contained in REV: a fast-forward (`git merge --ff-only REV`). REV's deliveries are on its first-parent line already, and then on this branch's.
2. **The other side's entries:** per table, the commits on REV's first-parent line that are not in HEAD (`git log --first-parent HEAD..REV`) and changed the table or added one of its delivery records, oldest first, each with its commit date: `delivery:<id>` for deliveries, `commit:<sha>` for the others (hand edits, and merges made on that branch). Empty commits don't count.
   - **Already applied:** a delivery whose record name is already in HEAD's tree, e.g. because the branches were merged before in the other direction, is skipped and reported. If the two records with that name hold different hashes, that is an error.
   - **New tables:** a table that REV defines and HEAD doesn't is created first, as a replay of its `create` commit (its spec added to HEAD's `tables.json`, its attribute line, its empty file), so its entries follow on this branch. A table the other branch moved, removed or defined differently is an error for now.
3. **Place them.** The entries are merged into this branch's plan by date: each one goes directly before the table's next commit with a later date, or at the tip; on equal dates this branch's commit comes first. Commits that touch no table (code, docs) are not replayed: they arrive with the merge commit (step 5).
4. **Replay**, with the rules of 5c, step 4:
   | entry | new content of the table |
   |---|---|
   | delivery | its **delivered** change set applied to the new parent, with its command and the strict checks; its record is recomputed and keeps its name |
   | snapshot delivery | its own rows |
   | patch delivery, hand edit, or a merge on that branch | 3-way merge by key: base = its old parent (on REV), ours = the new parent, theirs = the commit; only the cells it changed carry over |

   Each replayed entry is a new commit holding only the table and its record files (and the original, with `keep_originals`), with the message, author and dates of the old commit. A failure (a strict check, a cell changed on both sides) aborts the whole merge before anything moves and names the commit, the delivery, the key and the reason. Resolving single rows comes later; until then the data has to be corrected on one of the branches first.
   - **All entries at the tip** (every entry of a table dated at or after that table's last commit here): the replayed commits are simply appended to this branch, nothing is rewritten, and the merge happens in place.
   - **An entry before a table's last commit** is a retrospective change: like `backfill`, it needs **`--clone DIR`**, and the result is built there with `history rebuild`, rebuild record included (`"command": "merge"`, the plan being this branch's plan plus REV's entries). The repository the command runs in never changes.
5. **The merge commit.** On top of the replayed commits, csvh runs `git merge --no-ff --no-commit REV` (with the table merge driver keeping our side), so git merges everything that isn't csvh's: code, docs, `tables.json` and `.gitattributes` with their own drivers. It then sets every table file and the `deliveries/` and `originals/` folders of the tables involved to their replayed state, which already contains both sides, and commits with git's merge message or `-m`. The merge commit has REV as its second parent, so git knows the branch is merged, and it changes no table compared with its first parent: for the tables it is an unrelated commit.
   - If other files conflict, the merge stays in progress, as with `git merge`: resolve them, then `git commit`. The replayed commits are on the branch already; `git merge --abort` followed by `git reset --keep <old HEAD>` (csvh prints it) undoes everything.
   - In clone mode the merge commit is made in the clone, after the rebuild record; on conflicts the clone is kept with the merge in progress.
6. **`--dry`** replays everything without moving any ref, and prints one line per entry (`merged`, `already applied`, with `+a -d ~u`, and its overrides, see 5e), whether the merge is in place or needs `--clone`, and the failures. Replaying REV's entries after this branch's commits is a rewrite in the sense of 5e: a snapshot of REV that sets back what this branch delivered is an override. **`--replay ID=patch|snapshot`** (repeatable) decides a derived delivery's replay, as the plan's `action` column does for `history rebuild`.

**Plain `git merge` with deliveries is reported, and can't be pushed.** A merge commit that brings deliveries of a table that are not on its first-parent line (records added on the second parent's first-parent line since the fork point that the first parent doesn't have) is:
- refused by the **pre-commit** hook while a merge is in progress (`MERGE_HEAD`), i.e. when a merge with conflicts, or one made with `--no-commit`, is concluded with `git commit`; the message says `git merge --abort`, then `csvh merge <branch>`;
- reported right after a merge git commits itself, by a new **post-merge** hook, with the way out: `git reset --keep HEAD^`, then `csvh merge <branch>`. git gives no earlier chance: its pre-merge-commit hook runs before `MERGE_HEAD` is written, so it can't see what is merged. `csvh install` installs the new hook, so the install level goes to 2 (see 13);
- reported by **`csvh check`** for every merge commit in its range, and therefore refused by the **pre-push** hook. That also catches merges made where no hooks run, e.g. the merge button of a hosting service. To merge a pull request with deliveries, run `csvh merge` locally and push; the hosting service then sees the branch as merged.

Patch deliveries are deliveries: a branch with them needs `csvh merge`, which replays them per cell. Branches with hand edits only can still be merged with plain `git merge`, whose per-cell merge (9) is the same as the replay's, including the conflict file. `--no-verify` gets past the hooks, but `check` still reports the merge.

**When the replay makes the other branch itself.** A replayed entry keeps its commit's tree changes, message, author and dates. If it lands on the parent it had, it is the same commit, with the same id. In clone mode that happens when the other branch's first entries come right after the fork point: then REV is contained in the rebuilt history, and no merge commit is needed.

**What this means for the views.** After `csvh merge`, every delivery of both branches is a delivery on the first-parent line with its own date, so `log`, `trace`, `timeline`, `show --at` and `history export` show them as if they had been delivered on this branch. `compare` sees the replayed states as new states. `rebuild` and `backfill` find no merges with deliveries behind them, so their per-cell replay of merges (5c, step 4) only ever carries hand edits.

**Not covered for now:** `git rebase` and `git cherry-pick` of deliveries (their 3-way merge of the table doesn't replay the delivery, and `check` reports the result), moving or removing tables on the other branch, and resolving replay conflicts row by row.

**Layers.**
- `algebra`: nothing new; the replay of deliveries and hand edits exists (5c).
- `gitx`: `rev_merge_base`, the merge without commit with a config override, restoring paths from a commit.
- `domain`: the other side's entries (`merge_side`), the rebuild engine taking entries from commits outside the first-parent line (`Foreign` entries, inserted like moved deliveries, and hand edits replayed against their own parent) on a given head, replaying a `create`, and the guard (`merge_missing`, `check_merges`) used by the hooks and `check`.
- `workflows` / `entry`: `csvh merge`, the post-merge hook.

**Tests.**
- Two branches with deliveries after the fork point, all dated after the other side's last commit: `csvh merge` appends them in place; `log` lists every delivery with its own date; `check` passes; the merge commit has REV as second parent and changes no table.
- An entry of REV dated before HEAD's last commit: refused without `--clone`; with it, the clone has both branches' deliveries in date order, a rebuild record with `"command": "merge"`, and `show --at` finds REV's delivery at its date.
- A strict failure (an `insert` on REV of a key HEAD added) aborts without changing anything. A cell changed by hand on both sides aborts with the key and column.
- Merging back and forth: after `csvh merge side` on main and `csvh merge main` on side, a second `csvh merge` skips every delivery as already applied.
- A table created on REV is created here and filled by REV's deliveries.
- Plain `git merge` of a branch with deliveries is reported by the post-merge hook and by `check`; after `git reset --keep HEAD^`, `csvh merge` gives a history that passes `check`. A merge with hand edits only is not reported.
- A clone merge whose replay reproduces REV's commits needs no merge commit.
- Conflicts in other files leave the merge in progress; `git commit` finishes it and passes the hooks.

### 5e. Intent: edits, derived deliveries and overrides
A commit's content is always a full state; git stores snapshots. Whether a commit means *this is the whole table* (a snapshot) or *these cells change* (a change set) matters only when it is replayed on a new parent: in `history rebuild`, `backfill` and `csvh merge`. git takes the same view: it stores trees, but `rebase`, `cherry-pick` and `merge` apply a commit's diff against its parent. Its meaning on replay is the commit's **intent**, and csvh needs it stated, not guessed. Two cases lack it: edits committed with git, and deliveries made from the table's own earlier state.

**Edits are patches.** Someone who edits the csv changes some cells; the other rows are in the file because they were there, not because the editor confirmed them. Replayed as a snapshot, such an edit would set back everything the rewrite changed before it and the editor never saw: the cells an inserted snapshot corrected, or, in `csvh merge`, the other branch's deliveries dated before it. So an edit means its cell changes against its parent, each with the old value as its precondition.

**`csvh commit [-t T]… [--all] [--date DATE] [--label L] [--dry] [-m]`** delivers the working files' edits as **patch deliveries**, one commit per table. For a single table:
- The working file must differ from HEAD in its rows (an edit that only reorders rows or columns is no change) and must be a valid table: canonical after cleaning, the table's columns, unique keys, no newlines. Other rules as for every delivery (5): exactly one commit, holding the table and its record; not during a merge; atomic; `--date` with the date rules of 5c.
- The record stores the command `patch` and provenance as usual: the file name is the table's path, the hash that of the working file's bytes, the label defaults to `edit`. Its delivered change set is its effective change set, so, as for a snapshot, the record needs nothing else; `delivery show` prints the commit's effective change set.
- The generated message is `patch <table>: +a -d ~u`.
- On replay (5c, step 4; 5d, step 4) it is merged per cell: base = its old parent, ours = the new parent, theirs = its commit. A cell changed on both sides, or a row edited on one side and deleted on the other, is a conflict and fails the replay.
- `check` verifies a patch like every delivery: applying its delivered change set to the parent gives the committed table. A delivery replayed as a patch may change no rows any more, if the new parent has its changes already.
- A full replacement is not an edit: an extract pasted into the working file is discarded there and delivered with `snapshot --file`, so that it is replayed as a snapshot.

**Several tables: two commands.** They give different histories, so the command states which one is meant:
- **`csvh commit`**: one patch commit per table, in table-name order, all with the same date and message (the generated one names its table). Every commit is an ordinary patch delivery. Between them the history holds states where some tables are changed and others not yet; use it when the tables don't have to agree with each other. With one changed table, no `-t` is needed. With several, `commit` takes them only when they are named (`-t`, repeated) or with `--all`; otherwise it stops: `2 tables changed (orders, customers): name them with -t or use --all for one commit each, or use 'csvh group-commit' for one commit`. Splitting a change by habit then takes a decision.
- **`csvh group-commit [-t T]… [--date DATE] [--label L] [--dry] [-m]`**: one **group commit** holding the change of every changed table (or of the named ones) and each table's own patch record. No state in the history has only part of the change; use it when the tables must stay consistent with each other (e.g. keys referring from one table to another). With one table it is the same as `commit`.

Both are all or nothing: every table is checked first, and if one fails or a commit fails, nothing is committed and the working files, records and index are restored. The date must satisfy the date rules (5c) of every table involved.

**Group commits** are kept together wherever history is rewritten:
- Only patches can share a commit, for now. `check` accepts a commit with records of several tables only if all of them are patches, each changing its own table, and nothing else.
- `history export` writes one row per table, each with its own `delivery:<id>`. `history rebuild` refuses a plan in which the rows of one group commit differ in date or action, and one that changes a group commit but leaves out some of its rows, and names the commit; with the same date and action they move, drop or are replayed as one commit. A moved group is placed directly before the first commit that is a later-dated commit of any of its tables. If that place is before an earlier-dated commit of another of its tables (their commits interleave), the rebuild stops and asks for another date.
- On replay each table's patch is merged per cell (step 4) into one new commit; a conflict in any table fails the replay. `csvh merge` replays a group from the other branch the same way, as one commit.
- `log` shows the group commit for each of its tables, with `group: <other tables>`.

**Hand edits** are commits that change a table's rows without a delivery record. The **pre-commit hook** refuses them (a non-merge commit whose staged table differs in its rows from HEAD, and which adds none of the table's records) and says `csvh commit -t T`. `create`, `mv` and `upgrade` change no rows and pass; merge commits are left to the merge guard (5d). A hand edit that gets past the hook (`--no-verify`, a clone without hooks, a commit made on a hosting service) is replayed like a patch, the only reading that can't destroy data nobody saw. `check` lists hand edits as warnings, not errors, so that a history containing them stays valid; `log` shows them as `hand edit`, and a merge commit that changes a table as `merge`.

**Derived deliveries.** A snapshot claims two things: the file is the whole table (*complete*), and it comes from the source, not from the table's earlier state (*independent*). A rewrite can break either claim after the fact:
- **Derived from the table:** `snapshot --from REV` takes REV's state, made without what the rewrite inserts; an export that was edited and delivered again is the table's own earlier state. Such a snapshot is really a change against the state it came from, and replayed as a snapshot it sets back what was inserted before it. The same holds for a change-set delivery computed as a diff against the table.
- **Scoped sources:** a source that exports only active rows makes snapshots that, by snapshot rules, delete the historic rows a backfill inserts before them.

csvh can't tell from a file whether its claims hold. It shows where a rewrite collides with them, and the plan decides.

**Overrides.** When an entry E is replayed on a new parent P' instead of its old parent P, with the result R', an override is:
- a cell (key, column) with P'(cell) ≠ P(cell) and R'(cell) ≠ P'(cell): the rewrite changed it, and E changes it again, usually back;
- a row in P' but not in P that R' lacks: E deletes a row the rewrite added;
- a row in P but not in P' that R' has: E brings back a row the rewrite deleted.

Snapshots and change-set deliveries can have overrides; patches and hand edits can't, because the same collision is a conflict for them and fails the replay. An entry whose old parent is its new parent has none. Overrides are reported, not refused (with one exception, below):
- `--dry` of `history rebuild`, `backfill` and `csvh merge` prints one line per replayed entry with overrides: `overrides <entry>: +r -d ~c` (rows brought back, rows deleted, cells). `--dry --overrides` prints them as csv instead: `_table`, `_key` (the key as `id=1`, since a plan's tables have different key columns), `_entry`, `_kind` (`cell`, `delete`, `restore`), `_column`, `_before` (P), `_rewritten` (P'), `_replayed` (R'). `--overrides` without `--dry` is an error.
- A real run prints the same lines; tables without key columns have only the row kinds, with the whole row as `_key`.
- The rebuild record (5c, step 8) adds an entry for each replayed entry with overrides: `{"table": …, "source": "delivery:<id>", "action": "replayed", "overrides": {"restored": r, "deleted": d, "cells": c}}`.

**Deciding the replay.** The plan's `action` column (5c) sets how a `delivery:` entry is replayed:
- `keep`: by its kind, as in 5c, step 4;
- `patch`: as a patch: its effective change set at its old position, merged per cell like a hand edit. Its record becomes a patch record: command `patch`, `"was": "<old command>"`, the provenance kept, with the name unchanged. The delivered change set it had can still be read in the old history, through the rebuild record's commit map;
- `snapshot`: as a snapshot, confirmed; only meaningful for the exception below.

`csvh merge` has no plan file to edit, and takes the same decision as `--replay ID=patch|snapshot`.

**The exception: derived snapshots are refused.** A snapshot whose record has `from` (`snapshot --from REV`) is derived by construction. If its replay has overrides and its action is `keep`, the rebuild or merge fails, names the delivery and the number of overrides, and asks for the action `patch` or `snapshot` (`--replay` in `csvh merge`). Derivation that csvh can't see (an edited export) is caught only by the report.

**Edition.** Older csvh can't replay or check a `patch` record, which would normally need a new edition. csvh hasn't been used seriously yet, so patch deliveries stay in **edition 1**, as a breaking change listed in 13.

**Not covered for now:** `csvh commit --as snapshot` (deliver the working file as a snapshot); a `basis` field recording the state an arbitrary delivery was derived from; resolving overrides or patch conflicts row by row.

**Layers.**
- `algebra`: overrides from (P, P', R'), streaming like the 3-way merge; the patch replay is the existing per-cell merge.
- `domain`: the patch record and its check; the hand-edit rule for the hook and `check`; the `patch` and `snapshot` actions in the plan model; overrides and the derived-snapshot refusal in the rebuild engine.
- `workflows` / `entry`: `csvh commit`, `csvh group-commit`, `--overrides`, `--replay`.

**Tests.**
- `csvh commit` of an edited table makes one patch commit; `delivery show` gives its effective change set; `check` passes. An edit that only reorders is refused as no change.
- Two edited tables: a bare `csvh commit` refuses and lists them; `csvh commit --all` (or both `-t`) makes two patch commits, `csvh group-commit` one group commit with two records. A failure in the second table commits nothing with either command.
- A plan that gives the rows of a group commit different dates or actions is refused; moving the group moves both tables' changes in one commit; `csvh merge` replays it as one commit.
- A plain `git commit` of a changed table is refused by the hook; after `--no-verify`, `check` warns and `log` shows a hand edit.
- A snapshot inserted before a patch that changed another cell of the same row: both changes survive the rebuild. A patch of a cell the inserted snapshot also changed fails with the key and column.
- A snapshot inserted before a later snapshot: `--dry` reports the later snapshot's overrides with the right counts and cells; with the action `patch` for the later snapshot, the inserted cells survive where it didn't change them, and its record says `"was": "snapshot"`.
- A `snapshot --from` delivery with overrides fails the rebuild with the action `keep`, and succeeds with `patch` or `snapshot`; the same in `csvh merge` with `--replay`.
- A rebuild without changes reports no overrides.

### 6. Per-table options (`tables.json`)
| Option | Values (default first) |
|---|---|
| `storage` | `file` (tracked csv with filters) · `sharded` |
| `keep_originals` | `false` · `true` |

**`sharded` storage.** The canonical table is split by key hash into `.csvh/data/<table>/<shard>.csv`, which git tracks. The working csv is gitignored. `csvh stage -t T` takes the place of `git add`: it splits the working csv into shards and stages them. `csvh checkout -t T` writes the working csv from the shards, and a post-checkout/post-merge hook installed by `csvh install` runs it automatically. A commit only stores the shards that changed, so delta compression keeps working and no single file grows past host limits. Diff and merge run per shard. The storage mode is fixed (see 4b), so converting a table needs the future history-rewrite feature. Git LFS is not supported, because it breaks deltas and gets in the way of the clean filter.

### 7. CLAUDE.md
CLAUDE.md is a map of this plan, not a summary: a short description of csvh, a table of which section decides what, the layer rule and how to run the tests. Decisions are written only here, so they can't go stale in a copy. When a section is added, renumbered or retitled, the map follows.

### 8. Architecture: one package, one subpackage per layer
```
src/csvh/
  csvio/      L0  canonical dialect, row validation (field count, no newlines)
  algebra/    L1  schema, sorted streams, external sort, hunks→rows, apply,
                  rows_merge, change set + delivery record model, row versions (pure)
  gitx/       L2g typed git adapter, persistent cat-file --batch  (no table knowledge)
  store/      L2  table storage: file | sharded
  domain/     L3  registry + constants, delivery records, history views, diff/merge services
  workflows/  L4  create, rm, mv, deliveries, stage/checkout, history views, check, resolve, install
  entry/      L5  cli, git drivers (clean/diff/merge), hooks
```
- **Table-management commands are atomic.** `create`, `rm` and `mv` restore the files they changed and unstage everything if their commit fails. `mv` requires the table to be committed and unchanged since HEAD, so its commit is a pure move.
- **Imports only go downward.** `algebra` and `csvio` must not import `gitx`, and `store` and `gitx` are siblings above `algebra`, with `store` allowed to use `gitx`. `tests/test_layers.py` parses each module's imports with `ast` and fails if any import goes upward or sideways in a way that isn't allowed. There are no extra dependencies.
- **Each subpackage exposes its public API in `__init__.py`.** Other layers import only from there, never from a subpackage's internal modules (the test checks this as well).
- **Git filters start as one process per file** (`filter.csvh.clean = csvh filter-clean %f`). The driver code in `entry` stays a thin wrapper around a `domain` function that takes a path and an input stream and returns canonical bytes. Switching later to the long-running protocol (`filter.<name>.process`) then only changes `entry` and the config that `csvh install` writes.
- **Errors.** There is one base class, `CsvhError`. Each layer defines its own subclass in its own subpackage: `CsvFormatError` (L0), `SchemaError` / `ChangeSetError` (L1), `GitError` (L2g, carries git's stderr), `ConstantViolation` and `EditionError` (L3). Only `entry` turns them into messages and exit codes:

  | Exit code | Meaning |
  |---|---|
  | 0 | success |
  | 1 | user or data error (`CsvFormatError`, `SchemaError`, `ChangeSetError`, other `CsvhError`) |
  | 2 | usage error (argparse) |
  | 3 | `GitError` |
  | 4 | `ConstantViolation` |
  | 5 | `EditionError`: the repository or clone needs a different csvh (see 13) |

  Exceptions that aren't a `CsvhError` are bugs and show a traceback. Git drivers follow git's conventions: a failed clean filter makes git refuse the operation, and a merge driver signals a conflict with a non-zero exit, not an error.
- **Reuse from v1:** `table.py` → `csvio` + `algebra` (sort key changes to key-first), `ops.py` → applying change sets in `algebra`, `diff.py` → replaced by hunk pairing in `algebra` plus the diff service in `domain`, `store.py` → split into `gitx` (generic) and `domain`/`store`, `cli.py` → `entry`.

### 9. Merge conflicts: a separate conflict file
- **The merge driver** (`csvh merge-driver %O %A %B %P`, attribute `merge=csvh`) tries `git merge-file` on the canonical blobs first. If that conflicts (or its result isn't canonical with unique keys), it runs the key-aware `rows_merge` in L1. A side that can't be read as the table (e.g. committed without the filter) is merged as text with git's conflict markers, and the driver says why. Files that aren't tables are merged as text.
- **When conflicts remain**, the driver writes:
  - the **table** (`%A`) as valid canonical csv. Conflicting cells hold *ours*, and rows with a delete/modify conflict are kept. (When this equals our version, git leaves the working file as it was.)
  - **`.csvh/conflicts/<table>.csv`**, which lists one conflict per line:

    | key cols… | `_kind` | `_column` | `_base` | `_ours` | `_theirs` | `_resolved` |
    |---|---|---|---|---|---|---|
    | 7 | cell | name | Ann | Anna | Anne | |
    | 9 | delete-modify | | | delete | keep | |
    | 12 | add-add | age | | 30 | 31 | |

  It then exits non-zero, so git marks the path as unmerged.
- **Conflict files are never committed:** `.csvh/.gitignore` lists `conflicts/`. The pre-commit hook refuses a commit while a table's conflict file is pending, so an unresolved merge can't be committed by accident, not even after a plain `git add`. Deliveries to the table are refused too.
- **Pending vs stale:** a conflict file is pending while a merge, cherry-pick, revert or rebase is in progress or the table is unmerged. After `git merge --abort` it is stale: it blocks nothing, `csvh status` mentions it, and `csvh resolve` removes it.
- **Resolving:** fill in `_resolved`:

    | conflict | `_resolved` |
    |---|---|
    | cell | `ours`, `theirs`, `base`, or `=<value>` (`=` alone: empty value) |
    | add-add | `ours`, `theirs`, or `=<value>` |
    | delete-modify | `keep`, `delete`, `ours` or `theirs` |

  A literal value needs the `=` so that it can't be confused with the keywords, and so that an empty `_resolved` always means "not decided yet". Then `csvh resolve [-t T]` writes the decisions into the table, deletes the conflict file and runs `git add`; without `-t` it resolves every table with a conflict file. Undecided conflicts are an error, unless `--ours` or `--theirs` decides them. `csvh status` lists tables with pending conflicts.
- The `_` prefix is the same configurable prefix as `_op` in change sets.

### 10. Guarding against clones without `csvh install`
git can't require a filter, so a clone without `csvh install` would commit tables unsorted, and the order-independence would be lost for everybody.
- **`csvh check [A..B]`** checks every table blob in the range: it must be canonical, have the recorded columns, unique keys and no newlines, and every delivery record must match its commit: replaying the delivery on the parent gives the recorded table. It exits non-zero on violations (4 if a fixed property changed, 1 otherwise). `csvh install` adds a **pre-commit hook**, which checks the staged tables and pending conflicts and refuses a hand edit (see 5e), and a **pre-push hook**, which checks the commits being pushed. Existing hooks not written by csvh are left alone with a warning. The README shows how to run `csvh check` in **CI**. CI is the safeguard that also catches clones that never ran `csvh install`.
- **Warning on every csvh command:** if the repo has tables but `.git/config` lacks the csvh filter or drivers, csvh prints `warning: csvh drivers not installed in this clone; run 'csvh install'` to stderr and then continues.

### 11. Command reference
Commands that act on one table take `-t/--table` (default: the only table). Views take `--format` and `-o`, and use git's pager and colours on a terminal (see 12). Everything else is plain git (`branch`, `switch`, `commit`, `push`, `pull`, `fetch`, …).

| Group | Command | Purpose |
|---|---|---|
| setup | `csvh init` | set up csvh and `install`: in a git work tree prepare `.csvh/` (ignore file, inbox); elsewhere create a standalone repository with its git dir in `.csvh/git` |
| | `csvh git <args>` | run git on csvh's repository (needed in standalone mode) |
| | `csvh install` | once per clone: filter, diff and merge drivers, hooks (pre-commit, pre-push, post-checkout/post-merge for sharded tables) |
| tables | `csvh create <path> -k/--key … (--columns C,… \| --like F [--encoding ENC]) [--name N] [--storage file\|sharded] [--keep-originals]` | define an empty table (see 4b); fill it with a delivery |
| | `csvh rm -t T` | stop tracking it (the csv stays) |
| | `csvh mv -t T <newpath>` | move or rename the working file, in one commit |
| | `csvh tables` | list tables with path, key, storage and options |
| deliveries | `csvh apply -t T --file F [--dry [--summary]] [-m] [--encoding ENC] [--date DATE]` | change set with `_op` per row; one commit |
| | `csvh insert\|update\|upsert\|delete -t T --file F [same options]` | change set with one fixed operation; `append` is an alias of `insert` |
| | `csvh snapshot -t T --file F [same options]` | replace the whole table |
| | `csvh snapshot -t T --from REV [--date DATE] [--label L] [--dry] [-m]` | replace the whole table with its state at REV, recording where it came from (see 5) |
| | `csvh commit [-t T]… [--all] [--date DATE] [--label L] [--dry] [-m]` | deliver the edits of the working files as patches, one commit per table (see 5e) |
| | `csvh group-commit [-t T]… [--date DATE] [--label L] [--dry] [-m]` | deliver the edits of several tables as one group commit (see 5e) |
| | `csvh backfill --manifest M [-t T] [--clone DIR] [--dry]` | add dated snapshots; in place after the table's last commit, else into a new clone (see 5c) |
| working file | `csvh status` | per table: clean or changed, pending conflicts; missing-driver warning |
| | `csvh stage -t T` | sharded only: the replacement for `git add` |
| | `csvh checkout -t T` | sharded only: rebuild the working csv from the shards |
| history | `csvh show -t T REV\|--at DATE` | table at a state |
| | `csvh log -t T [A..B] [--changes] [--head N] [--order desc\|asc]` | commits: deliveries (patches included) and hand edits, with row counts |
| | `csvh diff -t T [A [B]] [--summary] [--format text\|csv\|json\|table]` | difference between states; `git diff` shows the text form through the driver |
| | `csvh delivery show <id>` | rebuild a delivered change set |
| | `csvh trace -t T [-k/--key VALUE…] [--file keys.csv] [A..B] [--encoding ENC] [--head N] [--order desc\|asc] [--format text\|csv\|json\|table]` | history of the given rows |
| | `csvh timeline -t T [A..B]` | whole history as one csv of row versions |
| | `csvh compare -t T A B` | compare two histories, see below |
| | `csvh history export [-t T]` | the history as a plan file (see 5c) |
| | `csvh history rebuild --plan P --clone DIR [--dry [--overrides]]` | build the history a plan describes, in a new clone |
| | `csvh history rebuilds [--format text\|json]` | the rebuild records on the current branch: when, from which old tip, what changed (see 5c) |
| | `csvh check [A..B]` | blobs canonical, columns, unique keys, no newlines, delivery records replay correctly |
| merging | `csvh merge REV [--clone DIR] [--dry] [--replay ID=patch\|snapshot] [-m MSG]` | merge a branch with deliveries: replay its entries by date, then the merge commit (see 5d) |
| | `csvh resolve -t T [--ours\|--theirs]` | apply conflict resolutions, delete the conflict file, `git add` |
| internal | `csvh filter-clean`, `csvh diff-driver`, `csvh merge-driver` | called by git only |

**`compare`** works on the first-parent history of A and B, restricted to commits that touched the table. Each commit is mapped to a *content id*: the blob id of the table (file storage) or the tree id of its shard directory (sharded). The table's path at each commit comes from that commit's `tables.json`, so `mv` doesn't break the comparison. It reports:
- the shared prefix of identical states,
- where the histories diverge,
- states reached on both sides after the divergence,
- whether the final states are identical.

To compare with another repository, first run `git fetch <url> <branch>:refs/remotes/other/<branch>`, then `csvh compare -t T main other/main`.

### 12. Output and user files
**How output is shown.**
| Command | Default format |
|---|---|
| `log`, `trace`, `diff`, `compare`, `status`, `check` | `text` |
| `show`, `delivery show`, `timeline`, `diff --format csv` | `csv` |

- **Formats:** `--format text|csv|json|table`, where it makes sense for the view. `table` prints aligned columns, for reading csv results in a terminal.
- **On a terminal:** text uses colour (`+` green, `-` red, `~` yellow), and long output goes through **git's pager** (`git var GIT_PAGER`, which respects `core.pager` and `GIT_PAGER`). If the pager program can't be found, csvh prints without one. On Windows, where git's default `less` lives in Git's own `usr/bin` and isn't on `PATH` for cmd or PowerShell, csvh uses it from there. `--no-pager` and `--color=never|always|auto` behave as in git.
- **When piped:** no colour and no pager, so output can be piped safely.
- **Long views:** `log` and `trace` show their latest 27 entries in `text`, `trace` also in `table` (`--head N|all`, see 5a).
- **Wide tables:** the `table` format (`show`, `delivery show`, `timeline`, `history export`, and the table of differences of `diff` and `trace`, see 5a) shows as many columns as fit the terminal width (`--cols fit`, the default). `--cols N` shows N columns, `--cols all` every one. Columns keep their order. The key columns and the columns csvh adds (`_op`, `_valid_from`, …) are always shown, in a table of differences also every column an update in it changed; the others are taken from the left while they fit. When columns are left out, a last line says how many: `… 4 columns not shown (--cols all shows them)`. Without a terminal (piped, or `-o`), `fit` shows every column. `csv` and `json` always have every column.
- **Settings:** preferences live in git config, so they can be set per repository or with `--global`: `csvh.head` (a count or `all`) is the default of `--head` in `text`, `csvh.cols` (`fit`, a count or `all`) the default of `--cols`. An invalid value is an error that names the key.
- csvh has no graphical visualization. Every view can produce csv or json, which external tools (spreadsheets, VisiData, pandas, SQL) can display.

**Keeping user files out of git.** csvh itself writes only tracked history (tables, `tables.json`, shards, delivery records) and ignored folders. To protect the files a user creates around it:
- **`.csvh/inbox/`** (ignored) is the place for incoming delivery files. Subfolders are allowed, e.g. one per supplier. When `--file` is a relative path and no such file exists in the current directory, csvh looks for it in the inbox (`--file supplier/x.csv` finds `.csvh/inbox/supplier/x.csv`, and nothing outside the inbox is found that way). After a successful delivery, a file taken from the inbox, given either way, is moved to `.csvh/inbox/applied/` under the same relative path; a file of that name already there is never overwritten (`x-2.csv`, …). Files already in `applied/` stay where they are. Its content is preserved in history anyway, through the delivery record and, with `keep_originals`, the original bytes.
- **`.csvh/out/`** (ignored): `-o NAME` with a bare name writes to `.csvh/out/NAME`. A path containing `/` is used as given.
- **Warning:** when `--file` or `-o` points to a file inside the work tree that is neither ignored nor a registered table, csvh prints `warning: <path> is inside the work tree and not ignored; it may get committed` (checked with `git check-ignore`), and then continues.

### 13. Editions: compatibility between csvh and the repositories it works on
csvh will change in ways that older repositories, or older copies of csvh, can't follow. Every repository therefore states which **edition** of csvh's on-disk contract it uses, and every csvh states which editions it can read and write. A mismatch is a clear error, never silent damage.

**What an edition covers.** Everything csvh writes into history and expects to read back:

| Part | Examples of incompatible changes |
|---|---|
| canonical form | dialect, encoding, quoting, column or row sort rule |
| `tables.json` | layout, meaning of a table option, a new option older csvh must not ignore |
| `.csvh/` layout | where delivery records, originals, shards live |
| sharded storage | shard naming, hash function |
| conflict file | columns of `.csvh/conflicts/<table>.csv` |
| delivery semantics | what `check` expects when it replays a record |

**Where it is stored.** In `tables.json`, as `"edition": N`. It is tracked, so every commit states its own edition, and every command already reads it. It replaces the `"format"` key there and the `"format"` key of delivery records: there is one number for the whole contract. csvh has not been in use, so the count starts over at **edition 1** (today's layout), with no aliases for earlier development formats.

**When to bump it.** Whenever an older csvh would read or write the repository wrongly. Never rely on older csvh ignoring something new: `TableSpec.from_json` ignores unknown options today, so a new option that matters is a new edition. Changes that older csvh handles correctly (a new command, a new view, a new output format) don't bump it.

**What csvh supports.** Each release has two constants: `EDITION`, the edition it creates and upgrades to, and `READS`, the editions it can read. `csvh --version` prints both: `csvh 0.3.0 (edition 3, reads 1-3)`. csvh keeps reading every edition it ever wrote, so old history stays readable without rewriting it.
- **Working state** (deliveries, `create`, `rm`, `mv`, the clean filter, the merge driver, `resolve`): needs the repository's current edition to be one csvh can write. A newer edition stops with `csvh: error: .csvh/tables.json is edition 4; this csvh reads up to edition 3: upgrade csvh` (exit code 5). An older one: csvh also writes the **previous** edition (`EDITION - 1`), so a team can update csvh on every machine first and upgrade the repository later. Anything older stops with `run 'csvh upgrade'`.
- **History** (`show`, `diff`, `log`, `trace`, `timeline`, `compare`, `check`, `delivery show`): each commit is read under the edition its own `tables.json` states. A commit whose edition isn't in `READS` stops the view with the same error.
- **Delivery records** have no version of their own: they are in the edition of the commit whose tree holds them. `csvh upgrade` converts the records in the tree along with everything else, and `check` replays a delivery on the commit that made it, so it always reads the record in that commit's edition.
- The clean filter never fails (see 10). On an edition it can't write, it stages the file unchanged with the warning; the pre-commit hook then refuses the commit.

**Upgrading a repository.** `csvh upgrade [--dry]` converts the current branch to `EDITION` in one commit: `tables.json`, every table blob and shard, the delivery records, and anything else the edition changes. Like a delivery it needs a clean tree and no pending conflicts, and `--dry` prints what would change. History before the commit stays in the old edition. Each branch is upgraded on its own.
- **Diff across an upgrade commit:** if the edition changed the canonical bytes, git's line diff no longer pairs rows (see 4a), so for a pair of commits in different editions csvh diffs with the streaming merge-join, reading each side in its own edition. This is the one place where the no-fallback decision of 4a is reopened.
- **Merging across editions is refused.** A merge between commits of different editions stops and asks to upgrade the other branch first. Three guards, because git calls a merge driver only when both sides changed a file:
  1. `tables.json` gets a merge driver of its own (`merge=csvh-registry` in `.gitattributes`, registered by `csvh install`). It merges the table entries and refuses if the editions differ. `.gitattributes` itself is merged with git's `union` driver (one independent line per table), so branches that both add a table merge without conflicts.
  2. The table merge driver reads the editions of `HEAD` and `MERGE_HEAD` (or `REBASE_HEAD`, `CHERRY_PICK_HEAD`) and refuses if they differ.
  3. The pre-commit hook and `csvh check` verify every table blob against the edition of its own commit, which catches what slipped past 1 and 2.

**Clones: the install level.** `csvh install` writes clone-local config that history doesn't carry: the drivers and the hooks. It records `csvh.install = <level>` in `.git/config` (starting at 1) and puts the level into the hook marker (`# installed by csvh, level 1`). The level is bumped when the driver command lines or the set of hooks change. The existing warning becomes `warning: csvh drivers outdated in this clone; run 'csvh install'` when the recorded level is lower than the running csvh's. A higher level is an error: the clone was set up by a newer csvh.

**Rollout of a new edition:** 1. Install the new csvh everywhere, CI included. 2. Run `csvh upgrade` on each branch that is still in use, and push. 3. Merge as usual. CI that still runs an old csvh fails on the upgraded branch with the "upgrade csvh" error, which is the intended signal.

**Visibility.** `csvh status` and `csvh tables --format json` show the repository's edition. `csvh check` reports the edition of each commit it checked when the range crosses an upgrade.

**Tests.** A frozen fixture repository per edition (a tarball under `tests/fixtures/`, created once by the release that introduced the edition) on which every history view and `check` must keep working and give the same output. Text and csv views stay byte for byte the same; a json view may gain keys, but every key it had keeps its value, so a new field (such as `kind` in `log`) needs no new edition. When a view's default changes on purpose (such as `trace`'s order), the fixture's arguments pin the old behaviour (`--order asc`) instead of re-recording the output; tests that an edition newer than `EDITION` is refused by every command, driver and hook; and `upgrade` round trips: `show` before and after gives the same rows.

**Versions and edition 1 until 1.0.0.** The edition stays 1 until csvh 1.0.0. Before that, changes that would need a new edition are made in edition 1 instead: a repository that uses one of them must be read with a csvh that has it, and an older csvh may fail on it or misread it. From 1.0.0 on, edition 1 is frozen, and the first incompatible change after it is edition 2.
- The version lives in `src/csvh/__init__.py` (`__version__`); `pyproject.toml` reads it from there.
- Every commit that changes behaviour in `src/` bumps the version and adds its entry to `CHANGELOG.md` in the same commit: a breaking change bumps the minor version and is listed under **Breaking**; any other change bumps the patch version. Commits that change only docs or tests don't bump it.
- **The agent plugin** (`plugin/`) has the same version as csvh: `version` in `plugin/.claude-plugin/plugin.json` equals `__version__`, and a test checks it. The plugin describes the csvh of its version, so a change of behaviour updates the plugin in the same commit where it concerns agents. A commit that changes only the plugin is released like a change of behaviour: it bumps the patch version and has a CHANGELOG entry under **Plugin**, because agents get the new text only when the version changes.

**Breaking changes planned within edition 1.** Each gets its CHANGELOG entry under **Breaking** when it is built:
- **Patch deliveries** (5e): the record command `patch`. Older csvh can't replay or check it.
- **Group commits** (5e): commits with records of several tables. Older csvh can't check them or keep them together in a rewrite.
- **Hand edits refused** (5e): the pre-commit hook refuses a plain `git commit` of changed rows; edits go through `csvh commit` or `csvh group-commit`.
- **Derived snapshots with overrides refused** (5e): a rebuild or merge that replays a `snapshot --from` delivery with overrides fails until the plan's action (or `--replay`) decides it; before, it succeeded.
- **Plans need `action`** (5c): `history rebuild` refuses plan files without the column, and a commit missing from the plan is an error instead of a drop. Plans written by an older `export` get the column `action` with `keep` on every row. Plans stored in rebuild records stay as they were; `check` verifies only their hash.

**First step (edition 1, no upgrade yet):** replace the `format` key of `tables.json` by `"edition": 1` and drop the one in delivery records, add `EDITION`/`READS`, the version output, the "upgrade csvh" error with its exit code, the install level and its warning, the `tables.json` merge driver, and the fixture for edition 1. `csvh upgrade` and the cross-edition diff come with the first real edition change.

## Phases
1. **Core:** `csvio` and `algebra`: key-sorted canonical form, external sort, pairing hunks into row changes, streaming apply, the change set and delivery record model, row versions (for `trace`/`timeline`), the 3-way merge, and the layer test. Pure library, fully unit-tested.
2. **Git integration:** `install` (drivers, hooks, missing-driver warning), `check`, `.gitattributes`, the clean filter and diff driver, `tables.json`, `create` / `rm` / `mv` / `tables`, `-t`, `status`, `show`, `diff` (all formats), output formats + pager + colour + `.csvh/out/`, `log`, `compare`, `trace`, `timeline`, `commit -- paths`.
3. **Standalone mode** (`.csvh/git`).
4. **Deliveries:** `apply`, the row commands, `snapshot` (one commit each, `--dry`), `.csvh/inbox/` and the not-ignored warning, delivery records, `delivery show`, `log --changes`, delivery columns in `trace`/`timeline`, and the delivery part of `check`.
5. **Merge driver:** 3-way merge by key, with a conflict format.
6. **Sharded storage**: shards, `stage`, `checkout`, and the hooks.
7. Update CLAUDE.md and README.
8. **Input encodings** (5b): `--encoding` for deliveries, `add` and `trace`, the warnings, the `encoding` field in provenance; then update the plugin's `references/transforming.md` to use `--encoding` instead of converting the file.
9. **Retrospective changes** (5c), in steps:
   1. `--date` for the deliveries and `add`, `as_of` in the provenance, record names from `as_of`, `show --at` over the table's own commits.
   2. `backfill` appending in place: the manifest, the checks, skipping entries already applied, `--dry`.
   3. `history export` and the plan format.
   4. Replay in `algebra`; rewriting commits and the local clone in `gitx`.
   5. `history rebuild --clone`, and `backfill` with entries before the table's last commit on top of it.
   6. Update CLAUDE.md, the README and the plugin's references.
10. **`create` replaces `add`** (4b): an empty table from `--columns` or `--like`; empty commits don't count for a table's dates, `history export` leaves them out, and `rebuild` places nothing before a table's creation. `add` is removed; the docs, examples and the plugin follow.
11. **Rebuild records** (5c, step 8): the record and plan file in `.csvh/rebuilds/`, the record commit and the `refs/csvh/rebuilt/` ref in the clone, the checks in `check`, `history rebuilds`; then CLAUDE.md, the README, example 3 and the plugin's `references/history.md`.
12. **`csvh merge`** (5d), in steps:
    1. In place: the other side's entries, already applied deliveries, replaying them at the tip (foreign items in the rebuild engine), the merge commit, `--dry`.
    2. The guard: `merge_missing` in the pre-commit hook, the new post-merge hook (install level 2), and `check` (and with it pre-push).
    3. New tables on the other branch.
    4. `--clone` for entries before a table's last commit, with the rebuild record.
    5. CLAUDE.md, the README and the plugin's references.
13. **`snapshot --from REV`** (5): the `from` field in provenance, the trailer, `log`, the check in `check`; then the README and the plugin.
14. **Intent** (5e), in steps:
    1. The `action` column in plans (5c): `export` writes `keep`, `rebuild` requires an action on every row and a row for every commit, `drop` replaces deleting the row, `new` marks file rows; `backfill` gives its entries `new`.
    2. Overrides: computed in the replay, printed by `--dry` and `--dry --overrides` of `rebuild`, `backfill` and `merge`, and stored in the rebuild record.
    3. The actions `patch` and `snapshot` in plans and `--replay` in `csvh merge`, replaying a delivery as a patch, and the refusal of derived snapshots with overrides. A delivery replayed as a patch gets a patch record, so the patch record comes with this step: its check, `delivery show`, `log`, and its replay in later rebuilds and merges.
    4. Patch deliveries from the working file: `csvh commit` (one table, and several with `-t` or `--all`).
    5. The pre-commit rule against hand edits; hand edits as warnings in `check` and as `hand edit` in `log`.
    6. Group commits: `csvh group-commit`, and keeping them together in `check`, `export`, `rebuild` and `merge`.
    7. The README, the plugin's references, and the map in CLAUDE.md (7). The breaking changes of 13 are in the CHANGELOG with the steps that make them.

## Verification
- Unit tests per phase. Property tests check that a reordered table gives identical canonical bytes, that applying `diff A B --format csv` to A gives B, that `delivery show` reproduces the delivered rows, and that the row versions in `timeline` rebuild every state from `show`.
- Integration tests in a temp outer git repo: reorder → `git status` clean; `git diff` shows the row diff; a merge between two branches changing different keys succeeds; the same cell changed on both sides gives a conflict; clone + `csvh install` works.
- Large-table check: generate a table with about 10M rows, check memory stays bounded during diff and apply, and check that the repo grows only by the changed shards.

## Open questions
None at the moment.

**Settled: editions (13).** A newer csvh also writes the previous edition, and it reads every edition it ever wrote. The count starts at edition 1, because csvh hasn't been in use: no compatibility with the development formats (`"format": 2` in `tables.json`, `"format": 1` in delivery records).

**Settled: no migration from v1.** v1 was never released, so v2 doesn't read v1's bare `.csvh` repos. `csvh init` / `csvh create` stop with a clear error if `.csvh/HEAD` exists (a v1 repo); the fix is to remove it and create the tables again.
