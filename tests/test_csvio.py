import io

import pytest

from csvh.csvio import (CsvFormatError, read_header, format_line, parse_line, read_csv, read_csv_bytes,
                        read_csv_path, to_bytes)


def rows_of(text):
    header, rows = read_csv(io.StringIO(text, newline=""))
    return header, list(rows)


def test_roundtrip_with_quoting():
    header = ("id", "note")
    rows = [("1", "has; semicolon"), ("2", 'quote "q"'), ("3", "")]
    data = to_bytes(header, rows)
    assert data == b'id;note\n1;"has; semicolon"\n2;"quote ""q"""\n3;\n'
    assert read_csv_bytes(data) == (header, rows)


def test_bom_crlf_and_blank_lines():
    h, r = read_csv_bytes("﻿id;x\r\n1;2\r\n\r\n3;4\r\n".encode())
    assert h == ("id", "x") and r == [("1", "2"), ("3", "4")]


@pytest.mark.parametrize("text,msg", [
    ("a;b\n1\n", r"1 field\(s\), header has 2"),
    ("a;b\n1;2;3\n", r"3 field\(s\)"),
    ('a;b\n1;"x\ny"\n', "newline"),
    ("a;a\n1;2\n", "duplicate column"),
    ("a;\n1;2\n", "empty column name"),
])
def test_invalid_input(text, msg):
    with pytest.raises(CsvFormatError, match=msg):
        rows_of(text)


def test_error_has_line_number():
    with pytest.raises(CsvFormatError, match=r"<csv>:3:"):
        rows_of("a;b\n1;2\n3\n")


def test_invalid_utf8():
    with pytest.raises(CsvFormatError, match="UTF-8"):
        read_csv_bytes(b"a\n\xff\n")


def test_empty_input():
    assert read_csv_bytes(b"") == ((), [])
    assert to_bytes((), []) == b""


def test_line_helpers():
    row = ("1", "a;b", "")
    assert parse_line(format_line(row), 3) == row
    with pytest.raises(CsvFormatError):
        parse_line("1;2", 3)


def test_read_path(tmp_path):
    p = tmp_path / "t.csv"
    p.write_bytes(b"a\n1\n")
    with read_csv_path(p) as (h, rows):
        assert (h, list(rows)) == (("a",), [("1",)])
    with pytest.raises(CsvFormatError, match="not found"):
        with read_csv_path(tmp_path / "missing.csv"):
            pass


def test_read_header_decodes_only_the_first_line(tmp_path):
    p = tmp_path / "x.csv"
    p.write_bytes("id;name\n1;Müller\n".encode("cp1252"))   # invalid UTF-8 after the header
    assert read_header(p) == ("id", "name")
    p.write_bytes("id;Präis\r\n1;x\r\n".encode("cp1252"))
    assert read_header(p, "cp1252") == ("id", "Präis")
    with pytest.raises(CsvFormatError, match="header is not valid utf-8"):
        read_header(p)
    p.write_bytes("id;ä\n1;2\n".encode("utf-16"))
    assert read_header(p, "utf-16") == ("id", "ä")
    p.write_bytes("\ufeffa;b".encode())
    assert read_header(p) == ("a", "b")
