"""csvh history export: the history as a plan file (docs/plan.md, section 5c)."""

import csv
import io
import json

from conftest import git, make_table


def plan(out):
    return list(csv.DictReader(io.StringIO(out), delimiter=";"))


def sha(repo, rev="HEAD"):
    return git("rev-parse", rev, cwd=repo).stdout.strip()


def date(repo, rev="HEAD"):
    return git("log", "-1", "--format=%cd", "--date=format-local:%Y-%m-%dT%H:%M:%SZ", rev,
               cwd=repo).stdout.strip()


def test_export_lists_deliveries_and_other_commits_of_the_table(repo, run, monkeypatch):
    monkeypatch.setenv("TZ", "UTC")
    (repo / "u.csv").write_text("id;age\n1;11\n")
    assert run("upsert", "--file", "u.csv", "--label", "supplier")[0] == 0
    upsert = sha(repo)
    assert run("upsert", "--file", "u.csv")[0] == 0          # changes nothing: still listed
    (repo / "other.txt").write_text("x\n")                     # unrelated: not listed
    git("add", "other.txt", cwd=repo)
    git("commit", "-q", "-m", "other", cwd=repo)
    (repo / "data/people.csv").write_text("id;name;age\n1;a;12\n")
    git("commit", "--no-verify", "-qam", "hand edit", cwd=repo)
    edit = sha(repo)

    code, out, err = run("history", "export")
    assert code == 0, err
    assert out.splitlines()[0] == "date;table;source;action;label"
    rows = plan(out)
    records = sorted(p.name[:-5] for p in (repo / ".csvh/deliveries/people").glob("*.json"))
    first = rows[0]["source"]                  # the fixture's snapshot; create is left out
    assert [(r["table"], r["source"], r["label"]) for r in rows] == [
        ("people", first, ""),
        ("people", f"delivery:{records[1]}", "supplier"),
        ("people", f"delivery:{records[2]}", ""),
        ("people", f"commit:{edit}", ""),
    ]
    assert first == f"delivery:{records[0]}" and records[1].endswith("-supplier")
    assert rows[1]["date"] == date(repo, upsert)
    assert rows[-1]["date"] == date(repo, edit)


def test_export_uses_the_dates_of_dated_deliveries(tmp_path, run, monkeypatch):
    d = tmp_path / "w"
    d.mkdir()
    git("init", "-q", "-b", "main", cwd=d)
    monkeypatch.chdir(d)
    make_table(run, "p.csv", "id", "id;v\n1;a\n", date="2024-01-31")
    (d / "s.csv").write_text("id;v\n1;b\n")
    assert run("snapshot", "--file", "s.csv", "--date", "2024-02-29T18:00:00+01:00",
               "--label", "erp")[0] == 0
    rows = plan(run("history", "export")[1])
    assert [r["date"] for r in rows] == ["2024-01-31T00:00:00Z", "2024-02-29T17:00:00Z"]
    assert rows[1]["source"].startswith("delivery:20240229T170000Z-")


def test_every_table_grouped_by_name_or_one_with_t(repo, run):
    make_table(run, "b.csv", "k", "k;v\n1;x\n")
    rows = plan(run("history", "export")[1])
    assert [r["table"] for r in rows] == ["b", "people"]
    rows = plan(run("history", "export", "-t", "people")[1])
    assert [r["table"] for r in rows] == ["people"]
    out = run("history", "export", "-t", "b", "--format", "json")[1]
    assert [r["table"] for r in json.loads(out)] == ["b"]
