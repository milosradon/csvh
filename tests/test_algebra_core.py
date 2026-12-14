import random

import pytest

from csvh.algebra import (DELETE, INSERT, UPDATE, Hunk, RowChange, Schema, SchemaError,
                          rows_canonicalize, rows_check_order, rows_diff, rows_diff_pair_hunks,
                          rows_diff_summarize, rows_diff_to_changeset, rows_join, rows_sort)
from csvh.csvio import format_line

S = Schema.of(["id", "name", "age"], ["id"])          # columns: age, id, name


def canon(header, rows, schema=S, **kw):
    return list(rows_canonicalize(schema, tuple(header), rows, **kw))


# ---- schema & canonical form ------------------------------------------------

def test_schema_validation():
    assert S.columns == ("age", "id", "name") and S.key_idx == (1,)
    with pytest.raises(SchemaError):
        Schema(("b", "a"))
    with pytest.raises(SchemaError, match="key column"):
        Schema.of(["a"], ["x"])


def test_canonical_form_ignores_row_and_column_order():
    a = canon(("id", "name", "age"), [("2", "b", "20"), ("1", "a", "10")])
    b = canon(("age", "name", "id"), [("10", "a", "1"), ("20", "b", "2")])
    assert a == b == [("10", "1", "a"), ("20", "2", "b")]


def test_canonical_sort_is_by_key_first():
    # by full row "9" < "10" would be wrong; by key id: "1" < "2"
    rows = canon(("id", "name", "age"), [("2", "x", "1"), ("1", "y", "9")])
    assert [r[1] for r in rows] == ["1", "2"]


def test_canonicalize_checks_columns_and_duplicates():
    with pytest.raises(SchemaError, match="missing column.*age"):
        canon(("id", "name"), [])
    with pytest.raises(SchemaError, match="unknown column.*x"):
        canon(("id", "name", "age", "x"), [])
    with pytest.raises(SchemaError, match="duplicate key.*id=1"):
        canon(("id", "name", "age"), [("1", "a", ""), ("1", "b", "")])


def test_keyless_table_sorts_by_row_and_allows_duplicates():
    s = Schema.of(["a", "b"])
    assert canon(("b", "a"), [("2", "x"), ("1", "x"), ("1", "x")], s) == \
        [("x", "1"), ("x", "1"), ("x", "2")]


def test_external_sort_matches_in_memory():
    rnd = random.Random(1)
    rows = [(str(rnd.randint(0, 999)), str(i)) for i in range(2000)]
    key = lambda r: (r[0],)  # noqa: E731
    assert list(rows_sort(rows, key, max_in_memory=37)) == sorted(rows, key=key)
    assert list(rows_sort(rows, key, max_in_memory=10_000)) == sorted(rows, key=key)
    assert list(rows_sort([], key, max_in_memory=3)) == []


def test_external_sort_keeps_awkward_cells():
    rows = [("", 'q"x'), ("a,b", ""), ("", "")]
    assert sorted(rows_sort(rows, lambda r: r, max_in_memory=1)) == sorted(rows)


def test_check_order():
    with pytest.raises(SchemaError, match="not in canonical order"):
        list(rows_check_order(S, [("", "2", ""), ("", "1", "")]))


def test_merge_join_detects_unsorted_input():
    with pytest.raises(SchemaError, match="not sorted"):
        list(rows_join(lambda x: x, [1, 3, 2], [2]))
    assert [(k, g) for k, g in rows_join(lambda x: x, [1, 2], [2, 3])] == \
        [(1, [[1], []]), (2, [[2], [2]]), (3, [[], [3]])]


# ---- diffs ---------------------------------------------------------------------

OLD = [("10", "1", "a"), ("20", "2", "b"), ("30", "3", "c")]
NEW = [("10", "1", "a"), ("21", "2", "b"), ("40", "4", "d")]


def test_diff_rows():
    changes = list(rows_diff(S, OLD, NEW))
    assert changes == [
        RowChange(UPDATE, ("2",), ("20", "2", "b"), ("21", "2", "b")),
        RowChange(DELETE, ("3",), ("30", "3", "c"), None),
        RowChange(INSERT, ("4",), None, ("40", "4", "d")),
    ]
    assert changes[0].cells(S) == [("age", "20", "21")]
    assert str(rows_diff_summarize(changes)) == "+1 -1 ~1"


def test_diff_rows_keyless_multiset():
    s = Schema.of(["x"])
    changes = list(rows_diff(s, [("1",), ("1",), ("2",)], [("1",), ("2",), ("3",)]))
    assert [(c.op, c.old or c.new) for c in changes] == [(DELETE, ("1",)), (INSERT, ("3",))]


def _hunks(old, new):
    """A tiny line diff (via difflib) standing in for git diff -U0."""
    import difflib
    a = [format_line(S.columns)] + [format_line(r) for r in old]
    b = [format_line(S.columns)] + [format_line(r) for r in new]
    out = []
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(a=a, b=b).get_opcodes():
        if tag != "equal":
            out.append(Hunk(i1 + 1, tuple(a[i1:i2]), j1 + 1, tuple(b[j1:j2])))
    return out


def test_pair_hunks_matches_merge_join_diff():
    assert rows_diff_pair_hunks(S, _hunks(OLD, NEW)) == list(rows_diff(S, OLD, NEW))


def test_pair_hunks_rejects_header_change():
    with pytest.raises(SchemaError, match="column set changed"):
        rows_diff_pair_hunks(S, [Hunk(1, ("age,id,name",), 1, ("age,id,nom",))])


def test_effective_changeset():
    header, rows = rows_diff_to_changeset(S, rows_diff(S, OLD, NEW))
    assert header == ("age", "id", "name", "_op")
    assert list(rows) == [("21", "2", "b", "update"), ("", "3", "", "delete"),
                          ("40", "4", "d", "insert")]
