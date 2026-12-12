from csvh.diff import diff_tables, format_diff
from csvh.table import Table


def test_keyed_diff():
    a = Table.from_text("id,name\n1,a\n2,b\n3,c\n")
    b = Table.from_text("name,id,extra\nB,2,\nc,3,\nd,4,x\n")
    d = diff_tables(a, b, ["id"])
    assert d.added_columns == ["extra"]
    assert [r["id"] for r in d.removed] == ["1"]
    assert [r["id"] for r in d.added] == ["4"]
    assert d.changed == [(("2",), [("name", "b", "B")])]
    out = format_diff(d)
    assert "+ column extra" in out and "name: 'b' -> 'B'" in out


def test_reorder_is_empty_diff():
    a = Table.from_text("id,name\n1,a\n2,b\n")
    b = Table.from_text("name,id\nb,2\na,1\n")
    assert diff_tables(a, b, ["id"]).empty


def test_multiset_diff_without_key():
    a = Table.from_text("x\n1\n1\n2\n")
    b = Table.from_text("x\n1\n2\n3\n")
    d = diff_tables(a, b, [])
    assert d.removed == [{"x": "1"}] and d.added == [{"x": "3"}] and not d.changed
