import pytest

from csvh import CsvhError
from csvh.table import Table


def test_order_independent_identity():
    a = Table.from_text("id,name\n1,a\n2,b\n")
    b = Table.from_text("name,id\nb,2\na,1\n")
    assert a.canonical_bytes() == b.canonical_bytes()
    assert a == b


def test_canonical_form():
    t = Table.from_text("b,a\n2,x\n1,y\n")
    assert t.canonical_bytes() == b"a,b\nx,2\ny,1\n"


def test_quoting_roundtrip():
    text = 'id,note\n1,"has, comma"\n2,"multi\nline"\n3,"quote ""q"""\n'
    t = Table.from_text(text)
    assert t.rows[1] == ["2", "multi\nline"]
    assert Table.from_bytes(t.to_bytes()).rows == t.rows


def test_short_rows_padded_long_rows_rejected():
    assert Table.from_text("a,b\n1\n").rows == [["1", ""]]
    with pytest.raises(CsvhError):
        Table.from_text("a,b\n1,2,3\n")


def test_duplicate_columns_rejected():
    with pytest.raises(CsvhError):
        Table.from_text("a,a\n1,2\n")


def test_bom_and_crlf():
    t = Table.from_bytes("﻿id,x\r\n1,2\r\n".encode())
    assert t.columns == ["id", "x"] and t.rows == [["1", "2"]]


def test_duplicate_keys():
    t = Table.from_text("id,x\n1,a\n1,b\n2,c\n")
    assert t.duplicate_keys(["id"]) == [("1",)]
    assert t.duplicate_keys([]) == []
