# Changelog

All notable changes to csvh are listed here. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow [Semantic Versioning](https://semver.org/).

Until 1.0.0, the repository edition stays 1 (docs/plan.md, 13). Changes that would need a new edition are listed under **Breaking** and bump the minor version; every other change of behaviour bumps the patch version.

## [Unreleased]

## [0.5.4]

### Added
- `-k` as the short form of `--key` in `csvh create` and `csvh trace` (docs/plan.md, 11).

### Plugin
- `-k` is mentioned with `csvh trace --key`.

## [0.5.3]

### Added
- `--format table` for `csvh diff` and `csvh trace`: a table of differences (docs/plan.md, 5a). One aligned row per change with `_op` and the table's columns (`trace` adds `_commit`, `_date`, `_delivery` in front). Inserts show the new row, deletes the old one; updates show the key and `old -> new` in the changed cells and leave the others empty. On a terminal each row has its operation's colour. `--cols` always keeps the key, the added and the changed columns; `trace` limits the table like the text (`--head`, default 27).
- `--order desc|asc` for `csvh log` and `csvh trace`: newest (the default) or oldest first, in every format (docs/plan.md, 5a). `--head` still keeps the latest entries, and the changes of one commit keep their key order.

### Changed
- `csvh trace` lists newest first, like `log`, in every format; `--order asc` gives the old order. The examples show the new order.

### Plugin
- The `table` format of `diff` and `trace`, and `--order` of `log` and `trace`, are described.

## [0.5.2]

### Added
- `--head N` for `csvh log` and `csvh trace`: only the latest N commits or row changes (docs/plan.md, 5a). In the text format the default is 27, and a last line says how many older entries were left out; `--head all` shows all; `--head 0` shows none. `csv` and `json` still give everything unless `--head` is given. `log` computes counts and changes only for the commits it shows.
- `--cols N|fit|all` for the `table` format (`show`, `delivery show`, `timeline`, `history export`): by default as many columns as fit the terminal width, all of them without a terminal. The key columns and the columns csvh adds are always shown; a last line says how many columns were left out (docs/plan.md, 12).
- Preferences in git config (per repository or `--global`): `csvh.head` and `csvh.cols` set the defaults of `--head` (text format) and `--cols`.

### Plugin
- The plugin's version now equals csvh's (docs/plan.md, 13); it was 0.1.0 since it was created.
- `--head`, `--cols` and the git config settings: the text of `log` and `trace` and the `table` format may leave entries or columns out; csv and json are complete. The `log --format json` fields `from`, `group` and `changes` are described.

## [0.5.1]

### Changed
- `csvh log` calls a merge commit that changed the table `merge` (also `kind` in `--format json`), not `hand edit`.
- A branch whose deliveries are all edits (patches) is rebased onto the target and taken fast-forward (docs/plan.md, 5d). On a plain `git merge` of such a branch, the merge guard, `check` and the post-merge hook point to the rebase instead of `csvh merge`.
- The examples are replayed with the current csvh: edits go through `csvh commit`, example 2 rebases a branch of edits.

## [0.5.0]

### Added
- `csvh group-commit [-t T]…`: the edits of several tables as patches in one commit, with one patch record per table (docs/plan.md, 5e). `log` shows such a group commit with `group: <other tables>` (`group` in `--format json`).
- `history rebuild`, `backfill` and `csvh merge` keep a group commit together: it is replayed, moved or dropped as one commit.
- With several changed tables, the error of a bare `csvh commit` also offers `csvh group-commit`.

### Breaking
- `check` refuses a commit with deliveries of several tables unless all of them are patches.
- `history rebuild` refuses a plan whose rows of one group commit differ in date or action, or that changes a group commit without listing all its rows.

## [0.4.0]

### Breaking
- The pre-commit hook refuses a plain `git commit` that changes a table's rows without a delivery record: deliver edits with `csvh commit` (docs/plan.md, 5e). `git commit --no-verify` still makes such a commit, a hand edit. Merge commits are left to the merge guard.
- `csvh log` calls commits without a delivery record `hand edit` instead of `edit`, also in `--format json` (`kind`).

### Added
- `csvh check` lists hand edits as warnings on stderr: they don't change its exit code or its `ok`, and don't stop the pre-push hook.

## [0.3.1]

### Added
- `csvh commit [-t T]… [--all] [--date] [--label] [--dry] [-m]` delivers the edits of working files as patch deliveries, one commit per table (docs/plan.md, 5e). With several changed tables they must be named or `--all` given; all or nothing.

## [0.3.0]

### Breaking
- A `snapshot --from` delivery that sets back what a rewrite changed (overrides) stops `history rebuild`, `backfill --clone` and `csvh merge` until its replay is decided: the plan's action `patch` or `snapshot`, or `csvh merge --replay ID=patch|snapshot` (docs/plan.md, 5e). Before, it was replayed as a snapshot.
- Patch records (`"command": "patch"`, with `"was"`): older csvh can't read or check them.

### Added
- Plan actions `patch` (replay a delivery per cell, keeping only the cells it changed; its record becomes a patch record) and `snapshot` (confirm a snapshot delivery as a snapshot).
- `csvh merge --replay ID=patch|snapshot` decides the replay of the merged branch's deliveries.
- `delivery show`, `check` and later rebuilds and merges handle patch records; a patch's delivered change set is its commit against its parent.

## [0.2.1]

### Added
- Overrides (docs/plan.md, 5e): `history rebuild`, `backfill` and `csvh merge` report, under each replayed delivery, what it sets back of the rewrite before it (cells changed back, rows deleted or brought back), and the rebuild record stores the counts. `--dry --overrides` prints every override as csv.

## [0.2.0]

### Breaking
- Plans need an `action` column (`keep`, `drop`, `new`; docs/plan.md, 5c). `history rebuild` refuses a plan without it, and a commit of the table that is missing from the plan is an error instead of being dropped: drop a delivery with the action `drop`. A plan from an older `history export` gets the column with `keep` on every row.

### Changed
- `history export` writes the `action` column, with `keep` on every row; `backfill` gives its new entries the action `new` in the plan it stores in the rebuild record.

## [0.1.0]

First development version (tag `initial-release` marks the start of the history).

### Added
- Tables in a git repository, stored in canonical form (columns by name, rows by key) through a clean filter; row diffs and a key-aware merge driver with a conflict file and `csvh resolve`. Standalone mode with its own repository in `.csvh/git`.
- Several tables per repository: `create` (empty tables), `rm`, `mv`, `tables`; sharded storage for large tables.
- Deliveries, each one commit with a delivery record: `apply`, `insert`/`append`, `update`, `upsert`, `delete`, `snapshot --file`, and `snapshot --from REV`. Input encodings with `--encoding`.
- Views: `show` (also `--at DATE`), `log`, `diff` (text, csv, json), `delivery show`, `trace`, `timeline`, `compare`, `status`, `check`.
- Dated deliveries (`--date`), `backfill` from a manifest, `history export` and `history rebuild --clone`, with rebuild records and `history rebuilds`.
- `csvh merge`: merging branches with deliveries by replaying them by date; hooks that report plain `git merge` of deliveries.
- Editions: `csvh --version` prints the edition (1) and the editions it reads.
