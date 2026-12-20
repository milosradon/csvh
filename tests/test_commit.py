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


def group(two, run, date="2024-03-31"):
    (two / "p.csv").write_text("id;v\n1;A\n2;b\n")
    (two / "q.csv").write_text("id;v\n1;a\n2;B\n")
    code, out, err = run("group-commit", "--date", date, "-m", "p and q together")
    assert code == 0, err
    return head(two)


def plan_rows(run):
    import csv
    import io
    code, out, err = run("history", "export")
    assert code == 0, err
    return list(csv.DictReader(io.StringIO(out), delimiter=";"))


def write_plan(two, rows, extra=""):
    text = "date;table;source;action;label\n" + "".join(
        f"{r['date']};{r['table']};{r['source']};{r['action']};{r['label']}\n" for r in rows)
    (two / "plan.csv").write_text(text + extra)
    return "plan.csv"


def test_group_commit_holds_several_tables(two, run):
    code, _, err = run("commit")
    assert code == 1 and "no table has changes" in err
    (two / "p.csv").write_text("id;v\n1;A\n2;b\n")
    (two / "q.csv").write_text("id;v\n1;a\n2;B\n")
    code, _, err = run("commit")
    assert code == 1 and "or use 'csvh group-commit' for one commit" in err
    c = group(two, run)
    assert git("show", "--name-only", "--format=", c, cwd=two).stdout.split() == [
        *[f".csvh/deliveries/{t}/{records(two, t)[-1].name}" for t in ("p", "q")],
        "p.csv", "q.csv"]
    assert ", group: q)" in run("log", "-t", "p")[1].splitlines()[0]
    assert json.loads(run("log", "-t", "q", "--format", "json")[1])[0]["group"] == ["p"]
    assert run("check")[0] == 0


def test_only_patches_share_a_commit(two, run):
    for t in ("p", "q"):
        (two / "ex" / f"{t}2.csv").write_text("id;v\n1;x\n")
        assert run("snapshot", "-t", t, "--file", f"ex/{t}2.csv")[0] == 0
    git("reset", "-q", "--soft", "HEAD~2", cwd=two)
    git("commit", "--no-verify", "-qm", "two snapshots in one commit", cwd=two)
    code, _, err = run("check")
    assert code == 1 and "only patches may share a commit" in err, err


def test_rebuilds_keep_a_group_commit_together(two, run, tmp_path, monkeypatch):
    group(two, run)
    rows = plan_rows(run)
    g = [r for r in rows if r["date"].startswith("2024-03-31")]
    assert len(g) == 2

    # a snapshot inserted before it: the group is replayed in place, still one commit
    (two / "ex" / "feb.csv").write_text("id;v\n1;a\n2;b\n3;c\n")
    code, out, err = run("history", "rebuild", "--plan",
                         write_plan(two, rows, "2024-02-15;p;ex/feb.csv;new;\n"),
                         "--clone", str(tmp_path / "ins"))
    assert code == 0, err
    c = tmp_path / "ins"
    assert git("log", "-1", "--skip=1", "--format=%s", cwd=c).stdout.strip() == \
        "p and q together"
    assert (c / "p.csv").read_text() == "id;v\n1;A\n2;b\n3;c\n"

    # its rows must agree, and a plan that changes it must list all of it
    for r in g:
        r["action"] = "drop"
    g[1]["action"] = "keep"
    code, _, err = run("history", "rebuild", "--plan", write_plan(two, rows), "--dry")
    assert code == 1 and "rows must have the same date and action" in err, err
    g[1]["action"] = "drop"
    code, _, err = run("history", "rebuild", "--plan",
                       write_plan(two, [r for r in rows if r["table"] == "p"]), "--dry")
    assert code == 1 and "must list its deliveries of q too" in err, err

    # dropped as a whole
    code, out, err = run("history", "rebuild", "--plan", write_plan(two, rows), "--clone",
                         str(tmp_path / "drop"))
    assert code == 0, err
    d = tmp_path / "drop"
    assert (d / "p.csv").read_text() == "id;v\n1;a\n2;b\n"
    assert (d / "q.csv").read_text() == "id;v\n1;a\n2;b\n"
    monkeypatch.chdir(d)
    assert run("check")[0] == 0


def test_a_moved_group_commit_stays_one_commit(two, run, tmp_path, monkeypatch):
    group(two, run)
    (two / "ex" / "apr.csv").write_text("id;v\n3;c\n")
    assert run("upsert", "-t", "p", "--file", "ex/apr.csv", "--date", "2024-04-30")[0] == 0
    rows = plan_rows(run)
    for r in rows:
        if r["date"].startswith("2024-03-31"):
            r["date"] = "2024-05-15"
    code, out, err = run("history", "rebuild", "--plan", write_plan(two, rows), "--clone",
                         str(tmp_path / "c"))
    assert code == 0, err
    c = tmp_path / "c"
    subjects = git("log", "--format=%s", cwd=c).stdout.splitlines()
    assert subjects[1] == "p and q together" and subjects[2].startswith("upsert")
    assert git("log", "-1", "--skip=1", "--format=%aI", cwd=c).stdout.startswith("2024-05-15")
    assert (c / "p.csv").read_text() == "id;v\n1;A\n2;b\n3;c\n"
    monkeypatch.chdir(c)
    assert run("check")[0] == 0
    assert ", group: q)" in run("log", "-t", "p")[1].splitlines()[0]


def test_csvh_merge_replays_a_group_commit_as_one_commit(two, run):
    git("checkout", "-qb", "side", cwd=two)
    group(two, run)
    git("checkout", "-q", "main", cwd=two)
    (two / "notes.txt").write_text("main\n")
    git("add", "notes.txt", cwd=two)
    git("commit", "-qm", "main work", cwd=two)
    code, out, err = run("merge", "side")
    assert code == 0, err
    first_parent = git("log", "--first-parent", "--format=%s", cwd=two).stdout.splitlines()
    assert first_parent[1] == "p and q together" and first_parent[2] == "main work"
    assert first_parent.count("p and q together") == 1
    assert (two / "p.csv").read_text() == "id;v\n1;A\n2;b\n"
    assert (two / "q.csv").read_text() == "id;v\n1;a\n2;B\n"
    assert run("check")[0] == 0


def test_a_branch_of_edits_is_rebased(two, run):
    """docs/plan.md, 5d: a branch whose deliveries are all patches is rebased, not merged."""
    git("switch", "-qc", "side", cwd=two)
    (two / "p.csv").write_text("id;v\n1;SIDE\n2;b\n")
    assert run("commit", "-m", "side edit")[0] == 0
    (two / "p.csv").write_text("id;v\n1;SIDE\n2;b\n3;new\n")
    assert run("commit", "-m", "side insert")[0] == 0
    git("switch", "-q", "main", cwd=two)
    (two / "ex" / "u.csv").write_text("id;v\n2;MAIN\n")
    assert run("update", "-t", "p", "--file", "ex/u.csv")[0] == 0

    # a plain merge is reported, and the guard points to the rebase
    p = git("merge", "--no-edit", "side", cwd=two)
    assert "rebase the branch onto this one" in p.stderr, p.stderr
    code, _, err = run("check")
    assert code == 1 and "the branch's deliveries are all edits (patches)" in err
    git("reset", "-q", "--keep", "HEAD^", cwd=two)

    git("switch", "-q", "side", cwd=two)
    git("rebase", "-q", "main", cwd=two)
    git("switch", "-q", "main", cwd=two)
    git("merge", "-q", "--ff-only", "side", cwd=two)
    assert (two / "p.csv").read_text() == "id;v\n1;SIDE\n2;MAIN\n3;new\n"
    assert run("check") [0] == 0
    log = run("log", "-t", "p")[1].splitlines()
    assert "side insert" in log[0] and "side edit" in log[1] and "-edit)" in log[1]


def test_a_rebase_stops_on_a_cell_changed_on_both_sides(two, run):
    git("switch", "-qc", "side", cwd=two)
    (two / "p.csv").write_text("id;v\n1;SIDE\n2;b\n")
    assert run("commit")[0] == 0
    git("switch", "-q", "main", cwd=two)
    (two / "ex" / "u.csv").write_text("id;v\n1;MAIN\n")
    assert run("update", "-t", "p", "--file", "ex/u.csv")[0] == 0
    git("switch", "-q", "side", cwd=two)
    p = git("rebase", "main", cwd=two, check=False)
    assert p.returncode != 0
    assert (two / ".csvh/conflicts/p.csv").read_text().splitlines()[1] == \
        "1;cell;v;a;MAIN;SIDE;"                          # _ours: the target, main
    assert run("resolve", "--theirs")[0] == 0
    git("-c", "core.editor=true", "rebase", "--continue", cwd=two)
    assert (two / "p.csv").read_text() == "id;v\n1;SIDE\n2;b\n"
    assert run("check")[0] == 0
