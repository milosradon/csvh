"""Replay engine (docs/plan.md, 5c): algebra.replay and the gitx object writers."""

import pytest

from conftest import git
from csvh import gitx
from csvh.algebra import (ALL_KEYS, LISTED_KEYS, ApplyStats, DeliveryReplay, KeyCollector,
                          Provenance, ReplayError, Schema, changeset_apply, changeset_read,
                          delivery_rebuild, delivery_record, delivery_snapshot_record,
                          replay_edit)

S = Schema.of(["id", "name", "age"], ["id"])          # columns: age, id, name
BASE = [("10", "1", "a"), ("20", "2", "b")]
PROV = Provenance("3fa9c1" + "0" * 58, "u.csv", "2026-12-12T15:30:00Z", "x")


def deliver(command, header, rows, base=BASE):
    """Apply a delivery the normal way: (result, record, keys file)."""
    cs = changeset_read(S, header, rows, forced_op=None if command == "apply" else command)
    stats, keys = ApplyStats(), KeyCollector()
    result = list(changeset_apply(base, cs, stats=stats, on_key=keys))
    record, keys_file = delivery_record(command, cs, stats, PROV, keys)
    return result, record, keys_file


def replay(record, keys_file, result, new_base):
    """Rebuild the delivered change set from the old commit, replay it on new_base."""
    header, delivered = delivery_rebuild(S, record, result, keys_file)
    r = DeliveryReplay(S, record, header, list(delivered), new_base)
    rows = list(r.rows)
    return rows, *r.record()


def test_delivery_on_a_new_base_keeps_its_delivered_change_set():
    # an upsert of every key: the record says ALL_KEYS
    result, record, keys_file = deliver("upsert", ("id", "age"), [("1", "11"), ("2", "21")])
    assert record.keys == ALL_KEYS and keys_file is None
    # an inserted snapshot added key 3: the upsert no longer covers every key
    new_base = [("10", "1", "A"), ("20", "2", "b"), ("30", "3", "c")]
    rows, rec, keys = replay(record, keys_file, result, new_base)
    assert rows == [("11", "1", "A"), ("21", "2", "b"), ("30", "3", "c")]
    assert rec.keys == LISTED_KEYS and rec.provenance == PROV and rec.command == "upsert"
    # the new commit's state and record rebuild exactly what was delivered
    before = list(delivery_rebuild(S, record, result, keys_file)[1])
    after = list(delivery_rebuild(S, rec, rows, keys)[1])
    assert after == before


def test_mixed_operations_replay():
    result, record, keys_file = deliver("apply", ("id", "name", "_op"),
                                        [("1", "z", "update"), ("2", "", "delete")])
    new_base = [("10", "1", "a"), ("20", "2", "b"), ("40", "4", "d")]
    rows, rec, keys = replay(record, keys_file, result, new_base)
    assert rows == [("10", "1", "z"), ("40", "4", "d")]
    assert rec.op is None and keys is not None


def test_strict_checks_fail_on_the_new_base():
    result, record, keys_file = deliver("insert", ("id", "name"), [("3", "c")])
    with pytest.raises(ReplayError, match=r"insert .*key already exists \(id=3\)"):
        replay(record, keys_file, result, BASE + [("30", "3", "c")])
    result, record, keys_file = deliver("update", ("id", "age"), [("2", "22")])
    with pytest.raises(ReplayError, match=r"no row with key \(id=2\)"):
        replay(record, keys_file, result, BASE[:1])


def test_snapshot_is_its_own_rows():
    record = delivery_snapshot_record(PROV)
    snap = [("5", "1", "s")]
    rows, rec, keys = replay(record, None, snap, BASE + [("30", "3", "c")])
    assert rows == snap and rec == record and keys is None


def test_record_needs_the_rows_consumed_first():
    result, record, keys_file = deliver("upsert", ("id", "age"), [("1", "11")])
    header, delivered = delivery_rebuild(S, record, result, keys_file)
    r = DeliveryReplay(S, record, header, list(delivered), BASE)
    with pytest.raises(RuntimeError):
        r.record()


def test_hand_edit_carries_only_its_cells():
    old_parent = BASE
    commit = [("10", "1", "a"), ("20", "2", "B")]                   # renamed 2
    new_parent = [("10", "1", "a"), ("25", "2", "b"), ("30", "3", "c")]   # aged 2, added 3
    assert list(replay_edit(S, old_parent, new_parent, commit)) == \
        [("10", "1", "a"), ("25", "2", "B"), ("30", "3", "c")]


def test_hand_edit_conflicts_abort():
    commit = [("10", "1", "a"), ("20", "2", "B")]
    new_parent = [("10", "1", "a"), ("20", "2", "X")]
    with pytest.raises(ReplayError, match=r"cell conflict at key \(id=2\), column name: "
                                          r"the new base has 'X', the commit 'B'"):
        list(replay_edit(S, BASE, new_parent, commit))
    # deleted by the inserted snapshot, modified by the commit
    with pytest.raises(ReplayError, match="delete-modify conflict at key \\(id=2\\)"):
        list(replay_edit(S, BASE, BASE[:1], commit))


def test_hand_edit_needs_a_key():
    keyless = Schema.of(["a"], [])
    with pytest.raises(ReplayError, match="cannot merge"):
        list(replay_edit(keyless, [("1",)], [("2",)], [("3",)]))


# ---- gitx: objects without a working tree ------------------------------------------------

@pytest.fixture
def g(tmp_path):
    d = tmp_path / "g"
    d.mkdir()
    git("init", "-q", "-b", "main", cwd=d)
    (d / "a.txt").write_text("a\n")
    (d / "b.txt").write_text("b\n")
    git("add", ".", cwd=d)
    git("commit", "-q", "-m", "first", cwd=d)
    return d, gitx.GitRepo.at(d)


def test_commit_round_trip_gives_the_same_commit(g, monkeypatch):
    d, repo = g
    monkeypatch.setenv("GIT_AUTHOR_NAME", "Ann Author")
    monkeypatch.setenv("GIT_AUTHOR_DATE", "2024-01-31T10:00:00+0100")
    monkeypatch.setenv("GIT_COMMITTER_DATE", "2024-02-01T09:00:00-0500")
    (d / "a.txt").write_text("a2\n")
    git("commit", "-q", "-am", "second\n\nbody with  spaces \n\nTrailer: x", "--cleanup=verbatim",
        cwd=d)
    info = gitx.obj_commit_read(repo, "HEAD")
    assert info.author.name == "Ann Author" and info.author.date == "1706691600 +0100"
    assert info.committer.date.endswith("-0500") and info.extra_headers == ()
    again = gitx.obj_commit_write(repo, info.tree, info.parents, info.message, info.author,
                                  info.committer)
    assert again == git("rev-parse", "HEAD", cwd=d).stdout.strip()


def test_tree_edit_leaves_index_and_working_tree_alone(g):
    d, repo = g
    (d / "b.txt").write_text("changed, not staged\n")
    index_before = (d / ".git" / "index").read_bytes()
    blob = gitx.obj_blob_write(repo, b"new;data\n")
    tree = gitx.obj_tree_edit(repo, "HEAD", {"a.txt": None, "dir/n.csv": blob})
    assert git("ls-tree", "-r", "--name-only", tree, cwd=d).stdout.split() == \
        ["b.txt", "dir/n.csv"]
    assert git("cat-file", "blob", f"{tree}:dir/n.csv", cwd=d).stdout == "new;data\n"
    assert (d / ".git" / "index").read_bytes() == index_before
    assert (d / "b.txt").read_text() == "changed, not staged\n"
    assert not (d / "dir").exists()
    empty = gitx.obj_tree_edit(repo, None, {"x": blob})
    assert git("ls-tree", "--name-only", empty, cwd=d).stdout.split() == ["x"]


def test_overrides_of_a_replayed_entry():
    """docs/plan.md, 5e: what an entry replayed on a new parent sets back."""
    from csvh.algebra import Override, OverrideCount, rows_overrides
    old_parent = BASE                                                    # 1: a/10, 2: b/20
    new_parent = [("11", "1", "a"), ("40", "4", "d")]     # aged 1, deleted 2, added 4
    result = [("10", "1", "a"), ("20", "2", "b"), ("30", "3", "c")]   # e.g. a snapshot
    got = list(rows_overrides(S, old_parent, new_parent, result))
    assert got == [Override("cell", ("1",), "age", "10", "11", "10"),
                   Override("restore", ("2",)), Override("delete", ("4",))]
    count = OverrideCount()
    for o in got:
        count.add(o)
    assert str(count) == "+1 -1 ~1" and count.as_dict() == {"restored": 1, "deleted": 1,
                                                            "cells": 1}
    # a row the rewrite added, changed again by the entry: its cells are overrides
    assert list(rows_overrides(S, [], [("1", "9", "x")], [("2", "9", "x")])) == \
        [Override("cell", ("9",), "age", "", "1", "2")]
    # nothing the rewrite changed, or the entry keeps the rewrite's values: none
    assert list(rows_overrides(S, BASE, BASE, result)) == []
    assert list(rows_overrides(S, BASE, new_parent, new_parent)) == []


def test_overrides_without_key_columns_are_rows_only():
    from csvh.algebra import Override, rows_overrides
    k = Schema.of(["a", "b"])
    old_parent = [("1", "x"), ("2", "y")]
    new_parent = [("1", "x"), ("1", "x"), ("3", "z")]    # one more (1,x), (2,y) gone, (3,z) new
    result = [("1", "x"), ("2", "y")]
    assert list(rows_overrides(k, old_parent, new_parent, result)) == [
        Override("delete", ("1", "x")), Override("restore", ("2", "y")),
        Override("delete", ("3", "z"))]
