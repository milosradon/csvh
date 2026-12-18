---
title: CSV History
date: 2026-12-12
---

csvh is a command line tool to create, maintain and analyze the commit history of a csv table. It builds on git's capabilities.

In contrast to conventional git, csvh regards two versions of a csv table identical, if they only differ in

* ... row order
* ... column order
* (... in the future, currently not implemented: the storage format)

csvh is supposed to integrate well in git repositories. If that is not possible, the table and its history facility must be gitignored.


# Developer details

Terms (see the glossary in docs/plan.md): change set = csv format of changes; delivery = applying an incoming file as one commit; delivery record = its json in .csvh/deliveries; delivered vs effective change set = what a delivery contained vs what actually changed; as-of date = the date a delivery's data is from (`--date`, `as_of` in the record); plan = a table's history as dated entries (`history export` / `history rebuild`); retrospective change = a snapshot inserted before a table's last commit.

The full design is in docs/plan.md; follow it.

* The history is the git history of the surrounding git repository. csvh hooks into git through .gitattributes: a clean filter stores the table in canonical form, a diff driver shows row diffs, and a merge driver merges by key. `csvh install` registers the drivers once per clone.
* Without a surrounding git repository, csvh keeps its own git repository in .csvh/git.
* The folder .csvh at the root of the work tree is tracked. It holds metadata: tables.json (table name → path, key, options), delivery records, and shards of large tables. Its untracked folders (listed in .csvh/.gitignore): conflicts/, inbox/ (incoming delivery files), out/ (files written by -o), and git/ (standalone only). Views print to stdout; csvh never writes files the user would have to keep out of git.
* Several tables per repository. `csvh create` defines a table and commits it empty; all rows arrive by deliveries, the first one included. A table's name, key columns, column set and storage mode (file or sharded) are fixed at creation; changing them is an error for now. `history rebuild` (docs/plan.md, 5c) is the first step of a history rewrite that could change them later. Cell values must not contain newlines.
* Dates: `--date` dates a delivery's commit, which all views use. A table's dates must increase along its own commits; unrelated commits and empty commits (no rows before and after, no delivery record, e.g. `create`) don't count, and `show --at` looks only at the table's commits. Inserting into the past rewrites history, so it is only done into a new clone (`history rebuild --clone`, `backfill --clone`); the repository it runs in never changes. The rebuild replays the later commits: snapshots are their own rows, deliveries are applied again with their strict checks (records recomputed), hand edits and merges carry over only the cells they changed. Each rebuild ends with a rebuild record commit (.csvh/rebuilds/: old tip, base, old→new commit map, the plan used); `check` reports records that were changed and commits rewritten without one.
* Merging branches with deliveries: `csvh merge REV` replays REV's deliveries (strictly) and hand edits (per cell) by date on the current branch's first-parent line, then makes the merge commit for everything else (docs/plan.md, 5d). Entries before a table's last commit need `--clone`, like `backfill`. A plain `git merge` that leaves deliveries off the first-parent line is reported by the post-merge hook and `check`, and refused by pre-push.
* Canonical form: columns sorted by name, rows sorted by key. Diffs come from git's line diff of the canonical blobs, which csvh pairs into row changes.
* Architecture: one package `csvh` with one subpackage per layer (csvio, algebra, gitx, store, domain, workflows, entry). Imports only go downward; tests/test_layers.py enforces this.


# Table features

* row insert
* row append
* row update
* row upsert
* row delete

Each row operation is a delivery: it reads a change set from a csv file (`--file`) and is applied with a delivery record as exactly one commit. append is an alias of insert, because row order carries no meaning.


# Further features

* Branching, and merging branches with deliveries (`csvh merge`)
* Diffing two commits
* Comparing two histories
* Several tables per repository
* Deliveries as csv files: change sets (apply, or one row operation) and snapshots (replace the whole table); a snapshot can also take a table's state at another branch or commit (`snapshot --from REV`, recorded in the record's `from` and a `Snapshot-From` trailer)
* Views of the history: table at a state, commit log, diff as text/csv/json, delivered change sets, row history (trace), timeline of row versions, check
* Dated deliveries (`--date`) and backfilling dated snapshots from a manifest (`backfill`)
* The history as a plan file (`history export`), and rebuilding an edited plan into a new clone (`history rebuild`): insert snapshots into the past, re-date, move or drop deliveries
 

