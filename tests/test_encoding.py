"""--encoding: incoming files in other encodings (plan 5b)."""

import hashlib
import json

import pytest

from conftest import git
from csvh.algebra import DeliveryRecord
from csvh.csvio import CsvFormatError, decode, normalize_encoding, transcode

CP1252 = "id;name\n1;Müller\n2;Café €\n3;Straße\n".encode("cp1252")


def test_normalize_encoding():
    assert normalize_encoding(None) == "utf-8"
    assert normalize_encoding("latin1") == normalize_encoding("ISO-8859-1") == "iso8859-1"
    with pytest.raises(CsvFormatError, match="unknown encoding: nope"):
        normalize_encoding("nope")


def test_decode_cp1252():
    text, warnings = decode(CP1252, "s.csv", "cp1252")
    assert text == "id;name\n1;Müller\n2;Café €\n3;Straße\n" and warnings == []


def test_decode_error_names_byte_line_and_fix():
    with pytest.raises(CsvFormatError) as e:
        decode(CP1252, "s.csv")
    assert str(e.value) == ("s.csv: not valid UTF-8 at byte 11 (line 2); "
                            "pass --encoding, e.g. --encoding cp1252")


def test_utf8_bom_and_utf16():
    assert decode("﻿a\n1\n".encode("utf-8"))[0] == "a\n1\n"
    assert decode("a;b\nä;1\n".encode("utf-16"), "x", "utf-16")[0] == "a;b\nä;1\n"


def test_warnings():
    utf8 = "id;name\n1;Müller\n".encode()
    assert decode(utf8, "s.csv", "cp1252")[1] == [
        "s.csv is valid UTF-8; --encoding cp1252 is probably wrong"]
    [w] = decode(CP1252, "s.csv", "latin-1")[1]
    assert "0x80-0x9F" in w and "--encoding cp1252" in w
    assert decode(b"id\n1\n", "s.csv", "cp1252")[1] == []         # plain ASCII: no warning


def test_transcode_streams_across_chunks(tmp_path, monkeypatch):
    monkeypatch.setattr("csvh.csvio.encoding._CHUNK", 5)
    src, dst = tmp_path / "s.csv", tmp_path / "d.csv"
    src.write_bytes("﻿id;name\n1;Müller\n".encode("utf-8"))
    assert transcode(src, dst, "utf-8") == []
    assert dst.read_text("utf-8") == "id;name\n1;Müller\n"
    src.write_bytes(b"id;name\n1;ok\n2;M\xfcller\n")
    with pytest.raises(CsvFormatError, match=r"at byte 16 \(line 3\)"):
        transcode(src, dst, "utf-8")
    assert not dst.exists()


def test_record_encoding_field_is_optional():
    d = {"command": "snapshot", "provenance": {"sha256": "ab" * 32, "filename": "f",
                                               "delivered_at": "2026-01-01T00:00:00Z"}}
    rec = DeliveryRecord.from_json(d)
    assert rec.provenance.encoding == "utf-8"
    assert "encoding" not in rec.to_json()["provenance"]


def test_delivery_with_encoding(repo, run):
    (repo / "d.csv").write_bytes("id;name\n1;Müller €\n3;Straße\n".encode("cp1252"))
    code, _, err = run("upsert", "--file", "d.csv")
    assert code == 1 and "not valid UTF-8 at byte" in err and "--encoding" in err
    code, out, err = run("upsert", "--file", "d.csv", "--encoding", "cp1252")
    assert code == 0, err
    assert git("show", "HEAD:data/people.csv", cwd=repo).stdout == \
        "age;id;name\n10;1;Müller €\n20;2;b\n;3;Straße\n"
    [rec] = (repo / ".csvh/deliveries/people").glob("*.json")
    prov = json.loads(rec.read_text())["provenance"]
    assert prov["encoding"] == "cp1252"
    assert prov["sha256"] == hashlib.sha256((repo / "d.csv").read_bytes()).hexdigest()
    assert run("check")[0] == 0


def test_delivery_warns_and_unknown_encoding_is_usage_error(repo, run):
    (repo / "d.csv").write_text("id;name\n1;Müller\n", encoding="utf-8")
    code, _, err = run("upsert", "--file", "d.csv", "--encoding", "cp1252", "--dry")
    assert code == 0 and "is valid UTF-8; --encoding cp1252 is probably wrong" in err
    with pytest.raises(SystemExit) as e:
        run("upsert", "--file", "d.csv", "--encoding", "nope")
    assert e.value.code == 2


def test_keep_originals_stores_the_bytes_as_delivered(tmp_path, run, monkeypatch):
    work = tmp_path / "w"
    work.mkdir()
    git("init", "-q", "-b", "main", cwd=work)
    (work / "t.csv").write_text("id;v\n1;a\n")
    monkeypatch.chdir(work)
    assert run("add", "t.csv", "--key", "id", "--keep-originals")[0] == 0
    raw = "id;v\n1;Café €\n".encode("cp1252")
    (work / "d.csv").write_bytes(raw)
    assert run("upsert", "--file", "d.csv", "--encoding", "cp1252")[0] == 0
    orig = next((work / ".csvh/originals/t").glob("*.csv"))
    assert orig.read_bytes() == raw
    assert run("check")[0] == 0


def test_add_converts_and_keeps_the_original(tmp_path, run, monkeypatch):
    work = tmp_path / "w"
    work.mkdir()
    git("init", "-q", "-b", "main", cwd=work)
    (work / "t.csv").write_bytes(CP1252)
    monkeypatch.chdir(work)
    code, _, err = run("add", "t.csv", "--key", "id")
    assert code == 1 and "not valid UTF-8 at byte" in err
    assert (work / "t.csv").read_bytes() == CP1252                     # untouched
    code, out, err = run("add", "t.csv", "--key", "id", "--encoding", "cp1252")
    assert code == 0, err
    assert "converted t.csv from cp1252 to UTF-8" in out
    assert (work / "t.csv").read_text("utf-8") == CP1252.decode("cp1252")
    assert (work / ".csvh/inbox/applied/t.csv").read_bytes() == CP1252
    assert git("status", "--porcelain", cwd=work).stdout == ""


def test_add_failure_restores_the_original(tmp_path, run, monkeypatch):
    work = tmp_path / "w"
    work.mkdir()
    git("init", "-q", "-b", "main", cwd=work)
    (work / "t.csv").write_bytes(CP1252)
    monkeypatch.chdir(work)
    code, _, err = run("add", "t.csv", "--key", "nokey", "--encoding", "cp1252")
    assert code == 1 and "key column(s) not in" in err
    assert (work / "t.csv").read_bytes() == CP1252
    assert not (work / "t.csv.csvh-utf8").exists()


def test_trace_keys_file_with_encoding(repo, run):
    (repo / "d.csv").write_bytes("id;name\n1;Müller\n".encode("cp1252"))
    assert run("upsert", "--file", "d.csv", "--encoding", "cp1252")[0] == 0
    (repo / "k.csv").write_bytes("id;name\n1;Müller\n".encode("cp1252"))
    code, out, err = run("trace", "--file", "k.csv", "--encoding", "cp1252")
    assert code == 0, err
    assert "Müller" in out
