"""history rebuild and backfill --clone (docs/plan.md, section 5c)."""

import csv
import io
import shutil

import pytest

from conftest import git


@pytest.fixture
def hist(tmp_path, monkeypatch, run):
    """A repo with unrelated work and table p (key id):

    create (now, empty) - snapshot Jan - unrelated - snapshot Feb (erp) - upsert Mar - hand edit (now) - unrelated
    """
    d = tmp_path / "src"
    (d / "ex").mkdir(parents=True)
    git("init", "-q", "-b", "main", cwd=d)
    (d / "code.py").write_text("v1\n")
    git("add", "code.py", cwd=d)
    git("commit", "-q", "-m", "work 1", cwd=d)
    monkeypatch.chdir(d)
    (d / "ex" / "jan.csv").write_text("id;v;w\n1;a;x\n2;b;x\n")
    assert run("create", "p.csv", "--key", "id", "--like", "ex/jan.csv")[0] == 0
    assert run("snapshot", "--file", "ex/jan.csv", "--date", "2024-01-31")[0] == 0
    (d / "code.py").write_text("v2\n")
    git("commit", "-qam", "work 2", cwd=d)
    (d / "ex" / "feb.csv").write_text("id;v;w\n1;A;x\n2;b;x\n3;c;x\n")
    assert run("snapshot", "--file", "ex/feb.csv", "--date", "2024-02-29", "--label", "erp")[0] == 0
    (d / "ex" / "mar.csv").write_text("id;w\n2;y\n")
    assert run("upsert", "--file", "ex/mar.csv", "--date", "2024-03-31")[0] == 0
    (d / "p.csv").write_text("id;v;w\n1;A;HAND\n2;b;y\n3;c;x\n")
    git("commit", "-qam", "hand edit", cwd=d)
    (d / "code.py").write_text("v3\n")
    git("commit", "-qam", "work 3", cwd=d)
    return d


def export(run, *args):
    code, out, err = run("history", "export", *args)
    assert code == 0, err
    return out


def write_plan(repo, text, name="plan.csv"):
    (repo / name).write_text(text)
    return name


def rows(text):
    return list(csv.DictReader(io.StringIO(text), delimiter=";"))


def head(repo):
    return git("rev-parse", "HEAD", cwd=repo).stdout.strip()


def log(repo):
    return git("log", "--first-parent", "--format=%s", cwd=repo).stdout.splitlines()[::-1]


def test_unchanged_plan_gives_the_same_commits(hist, run, tmp_path):
    p = write_plan(hist, export(run))
    code, out, err = run("history", "rebuild", "--plan", p, "--clone", str(tmp_path / "c"))
    assert code == 0, err
    assert "the plan matches the history: nothing to rebuild" in out
    assert head(tmp_path / "c") == head(hist)


def test_inserting_a_snapshot_into_the_past(hist, run, tmp_path, monkeypatch):
    before = head(hist)
    (hist / "ex" / "jan15.csv").write_text("id;v;w\n1;a;x\n2;B;x\n")
    # before the first delivery: placed after the table's empty create, which isn't in the plan
    assert "commit:" not in export(run).split("\n")[1]
    p = write_plan(hist, export(run) + "2024-01-15;p;ex/jan15.csv;late\n")
    code, out, err = run("history", "rebuild", "--plan", p, "--clone", str(tmp_path / "c"),
                         "--dry")
    assert code == 0, err
    assert "2024-01-15T00:00:00Z  p  ex/jan15.csv  new  +2 -0 ~0" in out
    assert not (tmp_path / "c").exists()

    p = write_plan(hist, export(run) + "2024-02-15;p;ex/jan15.csv;late\n")
    code, out, err = run("history", "rebuild", "--plan", p, "--clone", str(tmp_path / "c"),
                         "--dry")
    assert code == 0, err
    assert not (tmp_path / "c").exists()
    code, out, err = run("history", "rebuild", "--plan", p, "--clone", str(tmp_path / "c"))
    assert code == 0, err
    assert "2024-02-15T00:00:00Z  p  ex/jan15.csv  new  +0 -0 ~1" in out
    assert head(hist) == before                                   # the source is untouched

    c = tmp_path / "c"
    assert log(c) == ["work 1", "csvh: create table p", "snapshot jan.csv: +2 -0 ~0", "work 2",
                      "snapshot jan15.csv: +0 -0 ~1",
                      "snapshot feb.csv: +1 -0 ~1", "upsert mar.csv: +0 -0 ~1", "hand edit",
                      "work 3"]
    # unchanged prefix, unrelated content, the hand edit's cell, the working tree
    assert git("rev-parse", "HEAD~5", cwd=c).stdout == git("rev-parse", "HEAD~4",
                                                            cwd=hist).stdout
    assert (c / "code.py").read_text() == "v3\n"
    assert (c / "p.csv").read_text() == "id;v;w\n1;A;HAND\n2;b;y\n3;c;x\n"
    assert git("status", "--porcelain", cwd=c).stdout == ""
    monkeypatch.chdir(c)
    assert run("check")[0] == 0
    assert run("show", "--at", "2024-02-20")[1] == "id;v;w\n1;a;x\n2;B;x\n"
    assert rows(export(run))[1]["source"].startswith("delivery:20240215T000000Z-")
    assert git("config", "csvh.install", cwd=c).stdout.strip() != ""
    assert (c / ".csvh" / "inbox").is_dir()


def test_replay_failures_abort_without_a_clone(hist, run, tmp_path):
    # the inserted snapshot sets row 1's w, which the later hand edit changed too
    (hist / "ex" / "x.csv").write_text("id;v;w\n1;A;S\n2;b;x\n3;c;x\n")
    p = write_plan(hist, export(run) + "2024-03-15;p;ex/x.csv;\n")
    code, _, err = run("history", "rebuild", "--plan", p, "--clone", str(tmp_path / "c"))
    assert code == 1, err
    assert "cannot rebuild" in err and "(hand edit)" in err
    assert "cell conflict at key (id=1), column w: the new base has 'S', the commit 'HAND'" in err
    assert not (tmp_path / "c").exists()


def test_moving_redating_and_dropping_deliveries(hist, run, tmp_path, monkeypatch):
    plan = rows(export(run))
    feb, mar = plan[1], plan[2]
    assert feb["source"].startswith("delivery:") and mar["source"].startswith("delivery:")

    def rebuild(entries, name):
        text = "date;table;source;label\n" + "".join(
            f"{e['date']};{e['table']};{e['source']};{e['label']}\n" for e in entries)
        code, out, err = run("history", "rebuild", "--plan", write_plan(hist, text),
                             "--clone", str(tmp_path / name))
        return code, out, err

    # re-dated, order kept: the record is renamed after the new date
    code, out, err = rebuild([plan[0], dict(feb, date="2024-02-20"), *plan[2:]], "redated")
    assert code == 0, err
    assert "delivery:20240220T000000Z-" in out and "redated" in out
    monkeypatch.chdir(tmp_path / "redated")
    assert run("check")[0] == 0
    names = sorted(p.name for p in (tmp_path / "redated/.csvh/deliveries/p").glob("*.json"))
    assert names[1].startswith("20240220T000000Z-") and len(names) == 3

    # dropped: the upsert disappears with its record
    monkeypatch.chdir(hist)
    code, out, err = rebuild([plan[0], feb, *plan[3:]], "dropped")
    assert code == 0, err
    assert f"{mar['source']}  dropped" in out
    assert len(list((tmp_path / "dropped/.csvh/deliveries/p").glob("*.json"))) == 2
    monkeypatch.chdir(tmp_path / "dropped")
    assert run("check")[0] == 0

    # moved before the snapshot: the upsert then hits the January state
    monkeypatch.chdir(hist)
    code, out, err = rebuild([plan[0], dict(mar, date="2024-02-01"), feb, *plan[3:]], "moved")
    assert code == 0, err
    assert "moved" in out
    monkeypatch.chdir(tmp_path / "moved")
    assert run("check")[0] == 0
    assert run("show", "--at", "2024-02-10")[1] == "id;v;w\n1;a;x\n2;b;y\n"


@pytest.mark.parametrize("change, message", [
    (lambda r: r[3].update(date="2025-01-01"), "isn't a delivery and can't be moved"),
    (lambda r: r.pop(3), "is missing; commits that aren't deliveries can't be dropped"),
    (lambda r: r.append(dict(r[1])), "is listed twice"),
    (lambda r: r.append(dict(r[1], source="delivery:nope")), "is not in the history of table p"),
    (lambda r: r.append(dict(r[1], source="ex/none.csv")), "no such file: ex/none.csv"),
    (lambda r: r.append(dict(r[1], table="q")), "no table named 'q'"),
    (lambda r: r.append(dict(r[1], date="2999-01-01", source="ex/feb.csv")), "in the future"),
])
def test_invalid_plans(hist, run, tmp_path, change, message):
    plan = rows(export(run))
    change(plan)
    text = "date;table;source;label\n" + "".join(
        f"{e['date']};{e['table']};{e['source']};{e['label']}\n" for e in plan)
    code, _, err = run("history", "rebuild", "--plan", write_plan(hist, text), "--clone",
                       str(tmp_path / "c"))
    assert code == 1 and message in err, err
    assert not (tmp_path / "c").exists()


def test_clone_folder_must_be_new(hist, run, tmp_path):
    (tmp_path / "c").mkdir()
    code, _, err = run("history", "rebuild", "--plan", write_plan(hist, export(run)),
                       "--clone", str(tmp_path / "c"))
    assert code == 1 and "exists already" in err


def test_snapshot_plans_in_any_order_equal_loading_in_date_order(tmp_path, run, monkeypatch):
    """Loading snapshots out of order, then rebuilding, gives the trees of loading in order."""
    snaps = {f"2024-0{m}-01": f"id;v\n1;{m}\n{m};x\n" for m in range(2, 7)}

    def repo(name, dates):
        d = tmp_path / name
        (d / "ex").mkdir(parents=True)
        git("init", "-q", "-b", "main", cwd=d)
        monkeypatch.chdir(d)
        (d / "ex" / "jan.csv").write_text("id;v\n1;0\n")
        assert run("create", "p.csv", "--key", "id", "--columns", "id,v")[0] == 0
        assert run("snapshot", "--file", "ex/jan.csv", "--date", "2024-01-01")[0] == 0
        for date in dates:
            (d / "ex" / f"{date}.csv").write_text(snaps[date])
            assert run("snapshot", "--file", f"ex/{date}.csv", "--date", date)[0] == 0
        return d

    def tables(d):
        out = git("log", "--reverse", "--format=%H %cI", cwd=d).stdout.splitlines()
        return [(date, git("rev-parse", f"{c}:p.csv", cwd=d).stdout) for c, date in
                (line.split() for line in out)]

    ordered = repo("ordered", sorted(snaps))
    partial = repo("partial", ["2024-02-01", "2024-05-01"])
    for date in ("2024-03-01", "2024-06-01", "2024-04-01"):
        (partial / "ex" / f"{date}.csv").write_text(snaps[date])
    (partial / "late.csv").write_text("date;file\n2024-06-01;ex/2024-06-01.csv\n"
                                      "2024-03-01;ex/2024-03-01.csv\n"
                                      "2024-04-01;ex/2024-04-01.csv\n")
    code, out, err = run("backfill", "--manifest", "late.csv", "--clone", str(tmp_path / "c"))
    assert code == 0, err
    assert "3 delivered into the clone, 0 already applied" in out
    assert tables(tmp_path / "c")[1:] == tables(ordered)[1:]      # after the empty create
    monkeypatch.chdir(tmp_path / "c")
    assert run("check")[0] == 0
    code, out, _ = run("backfill", "--manifest", str(partial / "late.csv"), "--dry")
    assert out.splitlines()[-1] == "0 to deliver, 3 already applied (dry run: nothing written)"


def test_backfill_into_the_past_needs_a_clone(hist, run):
    (hist / "ex" / "x.csv").write_text("id;v;w\n1;a;x\n")
    (hist / "m.csv").write_text("date;file\n2024-02-15;ex/x.csv\n")
    before = head(hist)
    code, _, err = run("backfill", "--manifest", "m.csv")
    assert code == 1 and "pass --clone DIR" in err
    assert head(hist) == before


def test_merges_keep_their_second_parent(hist, run, tmp_path):
    git("checkout", "-q", "-b", "side", "HEAD~2", cwd=hist)
    (hist / "side.txt").write_text("s\n")
    git("add", "side.txt", cwd=hist)
    git("commit", "-q", "-m", "side work", cwd=hist)
    side = head(hist)
    git("checkout", "-q", "main", cwd=hist)
    git("merge", "-q", "--no-ff", "-m", "merge side", "side", cwd=hist)
    (hist / "ex" / "x.csv").write_text("id;v;w\n1;a;x\n2;B;x\n")
    p = write_plan(hist, export(run) + "2024-02-15;p;ex/x.csv;\n")
    code, _, err = run("history", "rebuild", "--plan", p, "--clone", str(tmp_path / "c"))
    assert code == 0, err
    c = tmp_path / "c"
    assert git("rev-parse", "HEAD^2", cwd=c).stdout.strip() == side
    assert (c / "side.txt").read_text() == "s\n"


def test_standalone_repositories(tmp_path, run, monkeypatch):
    d = tmp_path / "solo"
    d.mkdir()
    assert run("init", str(d))[0] == 0
    monkeypatch.chdir(d)
    (d / "a.csv").write_text("id;v\n1;a\n")
    assert run("create", "p.csv", "--key", "id", "--like", "a.csv")[0] == 0
    assert run("snapshot", "--file", "a.csv", "--date", "2024-01-01")[0] == 0
    (d / "s.csv").write_text("id;v\n1;c\n")
    assert run("snapshot", "--file", "s.csv", "--date", "2024-03-01")[0] == 0
    (d / "m.csv").write_text("id;v\n1;b\n")
    (d / "late.csv").write_text("date;file\n2024-02-01;m.csv\n")
    code, _, err = run("backfill", "--manifest", "late.csv", "--clone", str(tmp_path / "c"))
    assert code == 0, err
    c = tmp_path / "c"
    assert (c / ".csvh" / "git" / "HEAD").exists() and not (c / ".git").exists()
    monkeypatch.chdir(c)
    assert run("check")[0] == 0
    assert run("show", "--at", "2024-02-15")[1] == "id;v\n1;b\n"
    shutil.rmtree(c)
