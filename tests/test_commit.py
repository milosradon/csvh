"""csvh commit: edits of the working files delivered as patches (docs/plan.md, 5e)."""

import json

import pytest

from conftest import git


@pytest.fixture
def two(tmp_path, monkeypatch, run):
    """Tables p and q (key id), each with one snapshot delivery."""
    d = tmp_path / "r"
    (d / "ex").mkdir(parents=True)
    git("init", "-q", "-b", "main", cwd=d)
    (d / ".gitignore").write_text("ex/\n")
    git("add", ".gitignore", cwd=d)
    git("commit", "-q", "-m", "init", cwd=d)
    monkeypatch.chdir(d)
    for t in ("p", "q"):
        (d / "ex" / f"{t}.csv").write_text("id;v\n1;a\n2;b\n")
        assert run("create", f"{t}.csv", "--key", "id", "--like", f"ex/{t}.csv")[0] == 0
        assert run("snapshot", "-t", t, "--file", f"ex/{t}.csv", "--date", "2024-01-31")[0] == 0
    return d


def records(d, table):
    return sorted(p for p in (d / ".csvh/deliveries" / table).glob("*.json"))


def head(d):
    return git("rev-parse", "HEAD", cwd=d).stdout.strip()


def test_one_changed_table_becomes_a_patch_commit(two, run):
    (two / "p.csv").write_text("id;v\n1;A\n2;b\n3;c\n")
    code, out, err = run("commit", "--dry")
    assert code == 0, err
    assert "~ id=1  v: a -> A" in out and "patch p: +1 -0 ~1  (dry run" in out
    assert len(records(two, "p")) == 1

    code, out, err = run("commit", "--date", "2024-02-15", "--label", "fix")
    assert code == 0, err
    assert "to p as a patch: +1 -0 ~1" in out
    [_, rec] = records(two, "p")
    assert rec.name.startswith("20240215T000000Z-") and rec.stem.endswith("-fix")
    data = json.loads(rec.read_text())
    assert data["command"] == "patch" and "was" not in data and "columns" not in data
    assert data["provenance"]["filename"] == "p.csv"
    assert git("log", "-1", "--format=%s %aI", cwd=two).stdout.strip() == \
        "patch p: +1 -0 ~1 2024-02-15T00:00:00Z"
    assert git("show", "--name-only", "--format=", "HEAD", cwd=two).stdout.split() == \
        [f".csvh/deliveries/p/{rec.name}", "p.csv"]
    assert run("delivery", "show", rec.stem)[1] == "id;v;_op\n1;A;update\n3;c;insert\n"
    assert f"(delivery {rec.stem})" in run("log", "-t", "p")[1]
    assert run("check")[0] == 0
    assert git("status", "--porcelain", cwd=two).stdout == ""


def test_nothing_to_commit(two, run):
    (two / "p.csv").write_text("v;id\nb;2\na;1\n")                 # reordered only
    code, _, err = run("commit")
    assert code == 1 and "no table has changes to commit" in err
    code, _, err = run("commit", "-t", "p")
    assert code == 1 and "table p has no changes to commit" in err


def test_several_changed_tables_must_be_named(two, run):
    (two / "p.csv").write_text("id;v\n1;A\n2;b\n")
    (two / "q.csv").write_text("id;v\n1;a\n2;B\n")
    before = head(two)
    code, _, err = run("commit")
    assert code == 1 and "2 tables changed (p, q): name them with -t or use --all" in err
    code, _, err = run("commit", "-t", "p", "--all")
    assert code == 1 and "not both" in err
    assert head(two) == before

    code, out, err = run("commit", "-t", "q")
    assert code == 0, err
    assert git("status", "--porcelain", cwd=two).stdout.split() == ["M", "p.csv"]
    git("checkout", "-q", "p.csv", cwd=two)
    (two / "p.csv").write_text("id;v\n1;A\n2;b\n")
    (two / "q.csv").write_text("id;v\n1;a\n2;C\n")
    code, out, err = run("commit", "--all", "-m", "both")
    assert code == 0, err
    assert git("log", "-2", "--format=%s", cwd=two).stdout.split("\n")[:2] == ["both", "both"]
    assert [ln.split()[3] for ln in out.splitlines()] == ["p", "q"]
    assert run("check")[0] == 0


def test_a_failing_table_commits_nothing(two, run):
    (two / "p.csv").write_text("id;v\n1;A\n2;b\n")
    (two / "q.csv").write_text("id;v\n1;a\n1;b\n")                 # duplicate key
    before = head(two)
    code, _, err = run("commit", "--all")
    assert code == 1, err
    assert head(two) == before
    assert len(records(two, "p")) == 1 and len(records(two, "q")) == 1
    assert (two / "p.csv").read_text() == "id;v\n1;A\n2;b\n"      # the edit is kept
    assert not list(two.glob("*.csvh-new"))


def test_a_patch_keeps_only_its_cells_when_a_snapshot_is_inserted_before_it(two, run,
                                                                           tmp_path):
    (two / "ex" / "p.csv").write_text("id;v;w\n1;a;x\n2;b;x\n")
    d = two
    (d / "p.csv").write_text("id;v\n1;A\n2;b\n")                    # changes 1's v only
    assert run("commit", "-t", "p", "--date", "2024-03-31")[0] == 0
    (d / "ex" / "feb.csv").write_text("id;v\n1;a\n2;B\n3;c\n")      # 2 renamed, 3 new
    code, out, err = run("history", "export", "-t", "p")
    assert code == 0, err
    plan = out + "2024-02-15;p;ex/feb.csv;new;\n"
    (d / "plan.csv").write_text(plan)
    code, out, err = run("history", "rebuild", "--plan", "plan.csv", "--clone",
                         str(tmp_path / "c"))
    assert code == 0, err
    assert "overrides" not in out
    assert (tmp_path / "c" / "p.csv").read_text() == "id;v\n1;A\n2;B\n3;c\n"


def test_a_plain_git_commit_of_changed_rows_is_refused(two, run):
    """docs/plan.md, 5e: edits go through csvh commit; a hand edit needs --no-verify."""
    (two / "p.csv").write_text("id;v\n1;A\n2;b\n")
    p = git("commit", "-qam", "plain", cwd=two, check=False)
    assert p.returncode != 0
    assert "a plain commit of changed rows is a hand edit" in p.stderr
    assert "csvh commit -t p" in p.stderr
    # unrelated commits and csvh's own commits pass the hook
    (two / "notes.txt").write_text("x\n")
    git("add", "notes.txt", cwd=two)
    git("commit", "-qm", "notes", cwd=two)
    assert run("commit")[0] == 0

    (two / "q.csv").write_text("id;v\n1;a\n2;HAND\n")
    git("commit", "--no-verify", "-qam", "by hand", cwd=two)
    code, out, err = run("check")
    assert code == 0 and out == "ok\n"
    assert "q: warning: hand edit: rows changed without a delivery record" in err
    assert "(hand edit)" in run("log", "-t", "q")[1].splitlines()[0]
    out = json.loads(run("log", "-t", "q", "--format", "json")[1])
    assert out[0]["kind"] == "hand edit"
