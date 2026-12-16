"""Dated deliveries (docs/plan.md, section 5c): --date, as_of, show --at per table."""

import csv
import io
import json

import pytest

from conftest import git
from csvh.algebra import DeliveryRecord, Provenance, date_format, date_utc


@pytest.fixture
def busy(tmp_path, monkeypatch):
    """A git repo whose only commit is unrelated work, dated now."""
    d = tmp_path / "busy"
    d.mkdir()
    git("init", "-q", "-b", "main", cwd=d)
    (d / "code.py").write_text("print(1)\n")
    git("add", "code.py", cwd=d)
    git("commit", "-q", "-m", "unrelated work", cwd=d)
    monkeypatch.chdir(d)
    return d


def dates(repo, path):
    """(author date, committer date, subject) of the commits touching path, oldest first."""
    out = git("log", "--reverse", "--format=%aI|%cI|%s", "--", path, cwd=repo).stdout
    return [tuple(line.split("|", 2)) for line in out.splitlines()]


def build(repo, run):
    code, _, err = run("create", "p.csv", "--key", "id", "--columns", "id,v")   # dated now
    assert code == 0, err
    (repo / "jan.csv").write_text("id;v\n1;a\n2;b\n")
    code, _, err = run("snapshot", "--file", "jan.csv", "--date", "2024-01-31")
    assert code == 0, err
    (repo / "feb.csv").write_text("id;v\n1;A\n2;b\n3;c\n")
    code, _, err = run("snapshot", "--file", "feb.csv", "--date", "2024-02-29", "--label", "erp")
    assert code == 0, err
    (repo / "mar.csv").write_text("id;v\n1;A\n3;C\n")
    code, _, err = run("snapshot", "--file", "mar.csv", "--date", "2024-03-31T18:00:00+01:00")
    assert code == 0, err


def test_history_from_scratch_on_top_of_newer_work(busy, run):
    build(busy, run)
    created, *got = dates(busy, "p.csv")
    assert created[2] == "csvh: create table p" and not created[0].startswith("2024")
    assert [(a[:10], c[:10]) for a, c, _ in got] == [
        ("2024-01-31", "2024-01-31"), ("2024-02-29", "2024-02-29"), ("2024-03-31", "2024-03-31")]
    assert date_utc(got[2][1]) == date_utc("2024-03-31T17:00:00Z")

    recs = sorted((busy / ".csvh" / "deliveries" / "p").glob("*.json"))
    assert [r.name[:16] for r in recs] == ["20240131T000000Z", "20240229T000000Z",
                                           "20240331T170000Z"]
    feb = json.loads(recs[1].read_text())["provenance"]
    assert feb["as_of"] == "2024-02-29T00:00:00Z"
    assert not feb["delivered_at"].startswith("2024")      # the real time of the import
    assert recs[1].name.endswith("-erp.json")

    # show --at looks at the table's own commits, not at the newer unrelated one
    assert run("show", "--at", "2024-02-15")[1] == "id;v\n1;a\n2;b\n"
    assert run("show", "--at", "2024-03-31T16:00:00Z")[1] == "id;v\n1;A\n2;b\n3;c\n"
    assert run("show", "--at", "2025-06-01")[1] == "id;v\n1;A\n3;C\n"
    code, _, err = run("show", "--at", "2023-12-01")
    assert code == 1 and "does not exist at 2023-12-01" in err

    rows = list(csv.DictReader(io.StringIO(run("timeline")[1]), delimiter=";"))
    two = [r for r in rows if r["id"] == "2"]
    assert len(two) == 1
    assert two[0]["_valid_from"].startswith("2024-01-31")
    assert two[0]["_valid_to"].startswith("2024-03-31")


def test_date_rules(busy, run):
    build(busy, run)
    before = git("rev-parse", "HEAD", cwd=busy).stdout
    (busy / "x.csv").write_text("id;v\n1;x\n")
    code, _, err = run("upsert", "--file", "x.csv", "--date", "2024-03-01")
    assert code == 1
    assert "lies before the last commit of table p (2024-03-31T17:00:00Z" in err
    code, _, err = run("upsert", "--file", "x.csv", "--date", "2999-01-01")
    assert code == 1 and "lies in the future" in err
    with pytest.raises(SystemExit) as e:
        run("upsert", "--file", "x.csv", "--date", "31.01.2024")
    assert e.value.code == 2
    assert git("rev-parse", "HEAD", cwd=busy).stdout == before

    # --dry checks the date too and writes nothing
    code, _, err = run("upsert", "--file", "x.csv", "--date", "2024-03-01", "--dry")
    assert code == 1 and "lies before" in err
    assert run("upsert", "--file", "x.csv", "--date", "2024-04-01", "--dry")[0] == 0
    assert git("rev-parse", "HEAD", cwd=busy).stdout == before

    # the same date as the last commit is fine; without --date it is now
    assert run("upsert", "--file", "x.csv", "--date", "2024-03-31T17:00:00Z")[0] == 0
    (busy / "y.csv").write_text("id;v\n1;y\n")
    assert run("upsert", "--file", "y.csv")[0] == 0
    last = dates(busy, "p.csv")[-1]
    assert not last[1].startswith("2024")


def test_record_as_of_round_trip():
    prov = Provenance("ab" * 32, "f.csv", "2026-12-16T10:00:00Z", "erp",
                      as_of="2024-01-31T00:00:00Z")
    rec = DeliveryRecord("snapshot", prov)
    assert rec.name.startswith("20240131T000000Z-ababab-erp")
    assert DeliveryRecord.from_json(rec.to_json()) == rec
    old = DeliveryRecord("snapshot", Provenance("ab" * 32, "f.csv", "2026-12-16T10:00:00Z"))
    assert "as_of" not in old.to_json()["provenance"]
    assert old.name.startswith("20261216T100000Z")
    assert DeliveryRecord.from_json(old.to_json()).provenance.as_of == ""


def test_date_parsing():
    assert date_format(date_utc("2024-01-31")) == "2024-01-31T00:00:00Z"
    assert date_format(date_utc("2024-03-31T18:00:00+01:00")) == "2024-03-31T17:00:00Z"
    assert date_format(date_utc("2024-03-31T17:00:00Z")) == "2024-03-31T17:00:00Z"
    with pytest.raises(ValueError):
        date_utc("yesterday")


def test_empty_commits_dont_count_but_an_emptied_table_does(busy, run):
    assert run("create", "p.csv", "--key", "id", "--columns", "id,v")[0] == 0
    (busy / "a.csv").write_text("id;v\n1;a\n")
    assert run("snapshot", "--file", "a.csv", "--date", "2024-01-31")[0] == 0   # before create
    (busy / "d.csv").write_text("id\n1\n")
    assert run("delete", "--file", "d.csv", "--date", "2024-02-29")[0] == 0     # now empty
    code, _, err = run("snapshot", "--file", "a.csv", "--date", "2024-02-01")
    assert code == 1 and "lies before the last commit of table p (2024-02-29" in err
    # a table that never held rows has no date floor, even after more empty commits
    assert run("create", "q.csv", "--key", "k", "--columns", "k")[0] == 0
    (busy / "q.csv").write_text("k\n")
    git("commit", "-q", "--allow-empty", "-m", "nothing", cwd=busy)
    (busy / "b.csv").write_text("k\nx\n")
    assert run("snapshot", "-t", "q", "--file", "b.csv", "--date", "2020-01-01")[0] == 0
    assert run("show", "-t", "q", "--at", "2020-06-01")[1] == "k\nx\n"
