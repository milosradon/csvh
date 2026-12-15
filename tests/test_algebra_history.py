import pytest

from csvh.algebra import (ADD_ADD, CELL, DELETE_MODIFY, Conflict, Schema, SchemaError, Step,
                          history_timeline, history_trace, history_versions, rows_diff, rows_merge,
                          rows_merge_conflict_table)

S = Schema.of(["id", "name"], ["id"])                 # columns: id, name

STATES = [
    [("1", "a"), ("2", "b")],
    [("1", "a2"), ("2", "b"), ("3", "c")],
    [("1", "a2"), ("3", "c3")],
]
STEPS = [Step("c1", "2026-01-01", "d1"), Step("c2", "2026-02-01", ""), Step("c3", "2026-03-01", "d3")]


def history():
    prev = []
    for step, state in zip(STEPS, STATES):
        yield step, list(rows_diff(S, prev, state))
        prev = state


def test_trace():
    events = [(s.commit, c.op) for s, c in history_trace(S, history(), {("1",), ("2",)})]
    assert events == [("c1", "insert"), ("c1", "insert"), ("c2", "update"), ("c3", "delete")]


def test_timeline_rebuilds_every_state():
    header, rows = history_timeline(S, history_versions(S, history()), max_in_memory=2)
    rows = list(rows)
    assert header == ("id", "name", "_valid_from", "_valid_to", "_from_commit", "_to_commit",
                      "_delivery")
    assert rows[:2] == [("1", "a", "2026-01-01", "2026-02-01", "c1", "c2", "d1"),
                        ("1", "a2", "2026-02-01", "", "c2", "", "")]
    # the state at each commit = versions valid at that commit
    for i, (step, state) in enumerate(zip(STEPS, STATES)):
        valid = [r[:2] for r in rows
                 if r[2] <= step.date and (r[3] == "" or r[3] > step.date)]
        assert valid == state, step


def test_timeline_prefix_clash():
    s = Schema.of(["id", "_delivery"], ["id"])
    with pytest.raises(SchemaError, match="use another prefix"):
        history_timeline(s, [])


def test_merge3_clean():
    base = [("1", "a"), ("2", "b"), ("3", "c"), ("4", "d")]
    ours = [("1", "A"), ("2", "b"), ("3", "c"), ("5", "e")]     # change 1, delete 4, add 5
    theirs = [("1", "a"), ("2", "B"), ("4", "d"), ("6", "f")]   # change 2, delete 3, add 6
    conflicts = []
    assert list(rows_merge(S, base, ours, theirs, conflicts)) == \
        [("1", "A"), ("2", "B"), ("5", "e"), ("6", "f")]
    assert conflicts == []


def test_merge3_conflicts():
    base = [("1", "a"), ("2", "b"), ("3", "c")]
    ours = [("1", "X"), ("3", "c"), ("4", "o")]                # cell, delete 2, add 4
    theirs = [("1", "Y"), ("2", "B"), ("4", "t")]              # cell, modify 2, delete 3, add 4
    conflicts = []
    merged = list(rows_merge(S, base, ours, theirs, conflicts))
    assert merged == [("1", "X"), ("2", "B"), ("4", "o")]
    assert conflicts == [
        Conflict(CELL, ("1",), "name", "a", "X", "Y"),
        Conflict(DELETE_MODIFY, ("2",), "", "", "delete", "keep"),
        Conflict(ADD_ADD, ("4",), "name", "", "o", "t"),
    ]
    header, rows = rows_merge_conflict_table(S, conflicts)
    assert header == ("id", "_kind", "_column", "_base", "_ours", "_theirs", "_resolved")
    assert next(iter(rows)) == ("1", "cell", "name", "a", "X", "Y", "")


def test_versions_refuse_an_inconsistent_history():
    from csvh.algebra import INSERT, RowChange
    upd = [(Step("c1", "2026-01-01"), [RowChange("update", ("1",), ("1", "a"), ("1", "b"))])]
    with pytest.raises(SchemaError, match="has no row"):
        list(history_versions(S, upd))
    twice = [(Step(f"c{i}", f"2026-01-0{i}"), [RowChange(INSERT, ("1",), None, ("1", "a"))])
             for i in (1, 2)]
    with pytest.raises(SchemaError, match="already has a row"):
        list(history_versions(S, twice))
