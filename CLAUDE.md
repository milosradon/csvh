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


# The spec

docs/plan.md is the spec. Read the section before changing the behaviour it covers. When the design changes, change the spec first, then the code. This file says where things are decided, not what was decided: don't copy decisions here (docs/plan.md, 7).

| topic | docs/plan.md |
|---|---|
| terms | Glossary |
| history in git, `.csvh/`, canonical form, streaming, constants | 1–4b |
| deliveries, change sets, delivery records | 5 |
| views | 5a |
| encodings | 5b |
| dates, plans, `history rebuild`, `backfill`, rebuild records | 5c |
| `csvh merge` | 5d |
| edits, patch deliveries, group commits, hand edits, overrides | 5e |
| per-table options | 6 |
| layers | 8 |
| merge conflicts | 9 |
| hooks and `check` | 10 |
| command reference | 11 |
| output, user files | 12 |
| editions, versions, CHANGELOG | 13 |
| what is done, in which order | Phases |


# Code

* One package `csvh` in `src/`, one subpackage per layer: csvio, algebra, gitx, store, domain, workflows, entry. Imports only go downward; tests/test_layers.py enforces this.
* Every commit that changes behaviour in `src/`, or changes `plugin/`, bumps `__version__` in `src/csvh/__init__.py` and the plugin's version with it, and adds a CHANGELOG.md entry (docs/plan.md, 13).
* Tests: `uv run pytest`. The whole suite is slow (well over 5 minutes); run a path or `-k` while working, the full suite before committing.
