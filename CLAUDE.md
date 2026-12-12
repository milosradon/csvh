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

* The commit history is stored in the folder .csvh.


# Table features

* row insert
* row append
* row update
* row upsert
* row delete


# Further features

* Branching
* Diffing two commits
* Comparing two histories
 

