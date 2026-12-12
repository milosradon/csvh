import pytest

from csvh import CsvhError, ops
from csvh.table import Table

KEY = ["id"]


def tbl():
    return Table.from_text("id,name,age\n1,a,10\n2,b,20\n")


def test_insert():
    t = tbl()
    ops.insert(t, KEY, {"id": "3", "name": "c"})
    assert t.rows[-1] == ["3", "c", ""]
    with pytest.raises(CsvhError, match="already exists"):
        ops.insert(t, KEY, {"id": "1"})
    with pytest.raises(CsvhError, match="unknown column"):
        ops.insert(t, KEY, {"id": "9", "zzz": "1"})
    with pytest.raises(CsvhError, match="requires key"):
        ops.insert(t, KEY, {"name": "x"})


def test_append_skips_key_check():
    t = tbl()
    ops.append(t, KEY, [{"id": "1", "name": "dup"}, {"id": "5"}])
    assert len(t.rows) == 4
    assert t.duplicate_keys(KEY) == [("1",)]


def test_update():
    t = tbl()
    assert ops.update(t, KEY, {"id": "2", "age": "21"}) == 1
    assert t.rows[1] == ["2", "b", "21"]
    with pytest.raises(CsvhError, match="no row"):
        ops.update(t, KEY, {"id": "9", "age": "1"})


def test_upsert():
    t = tbl()
    assert ops.upsert(t, KEY, {"id": "1", "name": "z"}) == "updated"
    assert ops.upsert(t, KEY, {"id": "7", "name": "n"}) == "inserted"
    assert t.rows[0][1] == "z" and t.rows[-1] == ["7", "n", ""]


def test_delete():
    t = tbl()
    assert ops.delete(t, KEY, {"id": "1"}) == 1
    assert [r[0] for r in t.rows] == ["2"]
    with pytest.raises(CsvhError, match="no row"):
        ops.delete(t, KEY, {"id": "1"})


def test_unkeyed_table():
    t = Table.from_text("a,b\n1,x\n1,y\n")
    ops.insert(t, [], {"a": "1", "b": "x"})  # no key -> duplicates allowed
    assert ops.delete(t, [], {"a": "1", "b": "x"}) == 2
    with pytest.raises(CsvhError, match="requires a table with key"):
        ops.update(t, [], {"a": "1"})


def test_parse_assignments():
    assert ops.parse_assignments(["a=1", "b=x=y", "c="]) == {"a": "1", "b": "x=y", "c": ""}
    with pytest.raises(CsvhError):
        ops.parse_assignments(["nope"])
