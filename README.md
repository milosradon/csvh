# csvh
Historized csv tables

csvh keeps the commit history of a csv table on top of git. Two versions of a
table count as identical if they differ only in **row order** or **column order**.

## Install

```
pip install -e .
```

Requires Python ≥ 3.10 and `git` on the PATH.

## Usage

```
csvh init people.csv --key id            # start tracking (key columns optional)
csvh init new.csv --key id --columns id,name   # create a new, empty table

csvh insert id=3 name=Carol              # fails if key 3 exists
csvh append id=4 name=Dan                # no key check (checked at commit)
csvh append --from more.csv              # bulk append, columns matched by name
csvh update id=3 name=Caroline           # key must exist; sets only given columns
csvh upsert id=5 name=Eve                # update or insert
csvh delete id=4                         # delete by key
csvh status
csvh commit -m "add Carol"               # or pass -m to any row op to commit at once

csvh log [REV]
csvh diff [REV [REV]]                    # default: HEAD vs working table
csvh branch [NAME [START]]
csvh switch [-c] NAME [--force]
csvh checkout REV [--force]              # write the table at REV to the working file
csvh compare REV_A REV_B [--repo PATH]   # compare two histories by content
```

Row operations edit the working csv file in place and keep its physical row
and column order. `checkout` and `switch` write the table in canonical order.

## How it works

- The history lives in `.csvh/` next to the table. It is a bare git
  repository that csvh drives through git plumbing.
- Each commit stores `table.csv` in canonical form: columns sorted by name and
  rows sorted lexicographically. Equal tables therefore have the same blob id.
  `meta.json` holds the key columns.
- If the table is inside a git repository, `csvh init` adds `.csvh/` to that
  repository's top-level `.gitignore`, so the table itself can still be tracked.
- `compare` lines up the first-parent histories by content. It reports the
  shared prefix, where the histories diverge, and table states reached on both
  sides after divergence. `--repo` fetches another csvh repository so its
  history can be compared too.

## Development

```
pytest -q
```
