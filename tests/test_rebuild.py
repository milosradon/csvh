"""history rebuild and backfill --clone (docs/plan.md, section 5c)."""

import csv
import hashlib
import io
import json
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
    git("commit", "--no-verify", "-qam", "hand edit", cwd=d)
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


def plan_text(entries):
    return "date;table;source;action;label\n" + "".join(
        f"{e['date']};{e['table']};{e['source']};{e['action']};{e['label']}\n" for e in entries)


def head(repo, rev="HEAD"):
    return git("rev-parse", rev, cwd=repo).stdout.strip()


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
    p = write_plan(hist, export(run) + "2024-01-15;p;ex/jan15.csv;new;late\n")
    code, out, err = run("history", "rebuild", "--plan", p, "--clone", str(tmp_path / "c"),
                         "--dry")
    assert code == 0, err
    assert "2024-01-15T00:00:00Z  p  ex/jan15.csv  new  +2 -0 ~0" in out
    assert not (tmp_path / "c").exists()

    p = write_plan(hist, export(run) + "2024-02-15;p;ex/jan15.csv;new;late\n")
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
                      "work 3", "csvh: rebuild record"]
    # unchanged prefix, unrelated content, the hand edit's cell, the working tree
    assert git("rev-parse", "HEAD~6", cwd=c).stdout == git("rev-parse", "HEAD~4",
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
    p = write_plan(hist, export(run) + "2024-03-15;p;ex/x.csv;new;\n")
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
        text = plan_text(entries)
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
    code, out, err = rebuild([plan[0], feb, dict(mar, action="drop"), *plan[3:]], "dropped")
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
    (lambda r: r.pop(3), "is not in the plan; commits that aren't deliveries can't be dropped"),
    (lambda r: r.pop(2), "is not in the plan; set its action to drop to remove it"),
    (lambda r: r.append(dict(r[1])), "is listed twice"),
    (lambda r: r.append(dict(r[1], source="delivery:nope")), "is not in the history of table p"),
    (lambda r: r.append(dict(r[1], source="ex/none.csv", action="new")),
     "no such file: ex/none.csv"),
    (lambda r: r.append(dict(r[1], table="q")), "no table named 'q'"),
    (lambda r: r.append(dict(r[1], date="2999-01-01", source="ex/feb.csv", action="new")),
     "in the future"),
    (lambda r: r[1].update(action=""), "line 3: the action is empty"),
    (lambda r: r[1].update(action="move"), "line 3: unknown action 'move'"),
    (lambda r: r[1].update(action="new"), "is an existing delivery: its action can be keep, patch"),
    (lambda r: r[3].update(action="drop"), "isn't a delivery: its action can only be keep"),
    (lambda r: r.append(dict(r[1], source="ex/feb.csv")), "is a file: its action can only be new"),
])
def test_invalid_plans(hist, run, tmp_path, change, message):
    plan = rows(export(run))
    change(plan)
    text = plan_text(plan)
    code, _, err = run("history", "rebuild", "--plan", write_plan(hist, text), "--clone",
                       str(tmp_path / "c"))
    assert code == 1 and message in err, err
    assert not (tmp_path / "c").exists()


def test_overrides_are_reported_and_recorded(hist, run, tmp_path):
    """docs/plan.md, 5e: a later snapshot sets back what the inserted one changed."""
    (hist / "ex" / "x.csv").write_text("id;v;w\n1;Z;x\n4;d;x\n")   # 1 changed, 2 gone, 4 new
    p = write_plan(hist, export(run) + "2024-02-15;p;ex/x.csv;new;\n")
    feb = rows(export(run))[1]["source"]
    code, out, err = run("history", "rebuild", "--plan", p, "--dry")
    assert code == 0, err
    # the Feb snapshot is its own rows: unchanged, but it overrides the inserted snapshot
    assert f"{feb}  replayed  +2 -1 ~1" in out
    assert f"    overrides {feb}: +1 -1 ~1" in out
    assert out.count("overrides") == 1            # the later upsert and hand edit: same base

    code, out, err = run("history", "rebuild", "--plan", p, "--dry", "--overrides")
    assert code == 0, err
    assert rows(out) == [
        {"_table": "p", "_key": "id=1", "_entry": feb, "_kind": "cell", "_column": "v",
         "_before": "a", "_rewritten": "Z", "_replayed": "A"},
        {"_table": "p", "_key": "id=2", "_entry": feb, "_kind": "restore", "_column": "",
         "_before": "", "_rewritten": "", "_replayed": ""},
        {"_table": "p", "_key": "id=4", "_entry": feb, "_kind": "delete", "_column": "",
         "_before": "", "_rewritten": "", "_replayed": ""}]

    code, _, err = run("history", "rebuild", "--plan", p, "--clone", str(tmp_path / "c"),
                       "--overrides")
    assert code == 1 and "--overrides needs --dry" in err
    code, out, err = run("history", "rebuild", "--plan", p, "--clone", str(tmp_path / "c"))
    assert code == 0, err
    [rec] = records(tmp_path / "c")
    entries = json.loads(rec.read_text())["entries"]
    assert {"table": "p", "date": "2024-02-29T00:00:00Z", "source": feb, "action": "replayed",
            "overrides": {"restored": 1, "deleted": 1, "cells": 1}} in entries


def test_backfill_reports_overrides_too(hist, run):
    (hist / "ex" / "x.csv").write_text("id;v;w\n1;Z;x\n4;d;x\n")
    (hist / "m.csv").write_text("date;file\n2024-02-15;ex/x.csv\n")
    feb = rows(export(run))[1]["source"]
    code, out, err = run("backfill", "--manifest", "m.csv", "--dry")
    assert code == 0, err
    assert f"    overrides {feb}: +1 -1 ~1" in out
    code, out, err = run("backfill", "--manifest", "m.csv", "--dry", "--overrides")
    assert code == 0, err
    assert [r["_kind"] for r in rows(out)] == ["cell", "restore", "delete"]


def test_action_patch_replays_a_delivery_per_cell(hist, run, tmp_path, monkeypatch):
    """docs/plan.md, 5e: the Feb snapshot keeps only its own changes on the new base."""
    (hist / "ex" / "x.csv").write_text("id;v;w\n1;a;x\n2;Q;x\n4;d;x\n")   # 2 renamed, 4 new
    plan = rows(export(run)) + [{"date": "2024-02-15", "table": "p", "source": "ex/x.csv",
                                 "action": "new", "label": ""}]
    feb = plan[1]
    code, out, err = run("history", "rebuild", "--plan", write_plan(hist, plan_text(plan)),
                         "--dry")
    assert code == 0, err
    assert f"    overrides {feb['source']}: +0 -1 ~1" in out          # as a snapshot

    feb["action"] = "patch"
    code, out, err = run("history", "rebuild", "--plan", write_plan(hist, plan_text(plan)),
                         "--clone", str(tmp_path / "c"))
    assert code == 0, err
    assert f"{feb['source']}  patched  +1 -0 ~1" in out and "overrides" not in out
    c = tmp_path / "c"
    assert (c / "p.csv").read_text() == "id;v;w\n1;A;HAND\n2;Q;y\n3;c;x\n4;d;x\n"
    name = feb["source"].removeprefix("delivery:")
    record = json.loads((c / f".csvh/deliveries/p/{name}.json").read_text())
    assert record["command"] == "patch" and record["was"] == "snapshot"
    assert "columns" not in record
    monkeypatch.chdir(c)
    assert run("check")[0] == 0
    assert run("delivery", "show", name)[1] == "id;v;w;_op\n1;A;x;update\n3;c;x;insert\n"
    assert f"(delivery {name})" in run("log")[1]
    # a later rebuild replays the patch record per cell again, and patch on it is a no-op
    plan = rows(export(run))
    assert run("history", "rebuild", "--plan", write_plan(c, plan_text(plan)), "--dry")[0] == 0


def test_action_snapshot_needs_a_snapshot_delivery(hist, run, tmp_path):
    plan = rows(export(run))
    plan[2]["action"] = "snapshot"                                    # the March upsert
    code, _, err = run("history", "rebuild", "--plan", write_plan(hist, plan_text(plan)),
                       "--dry")
    assert code == 1 and "is a upsert delivery, not a snapshot" in err, err


def test_a_snapshot_from_another_state_with_overrides_needs_a_decision(hist, run, tmp_path):
    """docs/plan.md, 5e: snapshot --from is derived, so its overrides aren't taken silently."""
    assert run("snapshot", "--from", "HEAD")[0] == 0          # the table's own state, again
    (hist / "ex" / "x.csv").write_text("id;v;w\n1;a;x\n2;Q;x\n4;d;x\n")
    plan = rows(export(run)) + [{"date": "2024-02-15", "table": "p", "source": "ex/x.csv",
                                 "action": "new", "label": ""}]
    plan[1]["action"] = "patch"                                # Feb: keep only its own cells
    derived = plan[4]
    code, _, err = run("history", "rebuild", "--plan", write_plan(hist, plan_text(plan)),
                       "--dry")
    assert code == 1, err
    assert f"{derived['source']} is a snapshot taken from" in err
    assert "decide how to replay it: action patch or snapshot" in err
    for action, table in (("snapshot", "id;v;w\n1;A;HAND\n2;b;y\n3;c;x\n"),
                          ("patch", "id;v;w\n1;A;HAND\n2;Q;y\n3;c;x\n4;d;x\n")):
        derived["action"] = action
        clone = tmp_path / action
        code, out, err = run("history", "rebuild", "--plan",
                             write_plan(hist, plan_text(plan)), "--clone", str(clone))
        assert code == 0, err
        assert (clone / "p.csv").read_text() == table


def test_export_writes_keep_and_rebuild_needs_the_action_column(hist, run, tmp_path):
    assert {e["action"] for e in rows(export(run))} == {"keep"}
    old = "".join(";".join(line.split(";")[:3] + line.split(";")[4:]) + "\n"
                  for line in export(run).splitlines())
    code, _, err = run("history", "rebuild", "--plan", write_plan(hist, old), "--clone",
                       str(tmp_path / "c"))
    assert code == 1 and "missing column(s): action; a plan from an older" in err, err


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
    # after the empty create, and without the rebuild record on top
    assert tables(tmp_path / "c")[1:-1] == tables(ordered)[1:]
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
    p = write_plan(hist, export(run) + "2024-02-15;p;ex/x.csv;new;\n")
    code, _, err = run("history", "rebuild", "--plan", p, "--clone", str(tmp_path / "c"))
    assert code == 0, err
    c = tmp_path / "c"
    assert git("rev-parse", "HEAD~1^2", cwd=c).stdout.strip() == side      # under the record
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


# ---- rebuild records (section 5c, step 8) ------------------------------------------

def records(repo):
    return sorted((repo / ".csvh" / "rebuilds").glob("*.json"))


def test_a_rebuild_leaves_a_record(hist, run, tmp_path, monkeypatch):
    old_tip = head(hist)
    (hist / "ex" / "x.csv").write_text("id;v;w\n1;a;x\n2;B;x\n")
    plan = export(run) + "2024-02-15;p;ex/x.csv;new;late\n"
    p = write_plan(hist, plan)
    code, out, err = run("history", "rebuild", "--plan", p, "--clone", str(tmp_path / "c"))
    assert code == 0, err
    c = tmp_path / "c"
    [rec_path] = records(c)
    assert f"(rebuild record {rec_path.stem})" in out
    assert rec_path.stem.endswith("-" + old_tip[:10])
    assert log(c)[-1] == "csvh: rebuild record"
    added = git("show", "--name-only", "--format=", "HEAD", cwd=c).stdout.split()
    assert sorted(added) == [f".csvh/rebuilds/{rec_path.stem}.json",
                             f".csvh/rebuilds/{rec_path.stem}.plan.csv"]
    assert rec_path.with_suffix(".plan.csv").read_text() == plan          # byte for byte

    rec = json.loads(rec_path.read_text())
    assert rec["command"] == "history rebuild" and rec["branch"] == "main"
    assert rec["old_tip"] == old_tip and rec["tip"] == head(c, "HEAD~1")
    assert rec["plan"] == {"file": "plan.csv",
                           "sha256": hashlib.sha256(plan.encode()).hexdigest()}
    # the new snapshot, and the Feb snapshot, which sets its row 2 back (an override, 5e)
    new, feb = rec["entries"]
    assert new["source"] == "ex/x.csv" and new["action"] == "new"
    assert feb["action"] == "replayed" and feb["overrides"] == {"restored": 0, "deleted": 0,
                                                                "cells": 1}
    assert new["sha256"] == hashlib.sha256((hist / "ex/x.csv").read_bytes()).hexdigest()
    # every old commit from the start on maps to its new one; the new snapshot has no old one
    old_line = git("rev-list", "--first-parent", old_tip, cwd=hist).stdout.split()
    new_line = git("rev-list", "--first-parent", "HEAD~1", cwd=c).stdout.split()
    assert rec["base"] in old_line and rec["base"] in new_line
    olds = [m["old"] for m in rec["commits"] if m["old"]]
    news = [m["new"] for m in rec["commits"]]
    assert olds == old_line[:old_line.index(rec["base"])][::-1]
    assert news == new_line[:new_line.index(rec["base"])][::-1]
    assert [m["old"] is None for m in rec["commits"]].count(True) == 1
    # the old tip stays reachable in the clone, by a local ref
    assert git("rev-parse", f"refs/csvh/rebuilt/{old_tip[:10]}", cwd=c).stdout.strip() == old_tip

    monkeypatch.chdir(c)
    assert run("check")[0] == 0
    out = run("history", "rebuilds")[1].splitlines()
    assert out[0].startswith(rec["rebuilt_at"] + "  history rebuild  old tip " + old_tip[:10])
    assert "4 commit(s) rewritten" in out[0] and "ex/x.csv  new" in out[1]
    [j] = json.loads(run("history", "rebuilds", "--format", "json")[1])
    assert j["name"] == rec_path.stem and j["commit"] == head(c)
    assert run("log")[1].count("rebuild record") == 0           # not a commit of the table


def test_no_record_for_dry_runs_and_unchanged_plans(hist, run, tmp_path):
    p = write_plan(hist, export(run))
    assert run("history", "rebuild", "--plan", p, "--clone", str(tmp_path / "c"))[0] == 0
    assert records(tmp_path / "c") == []
    assert "no rebuild records" in run("history", "rebuilds")[1]


def test_records_accumulate_and_check_follows_them(hist, run, tmp_path, monkeypatch):
    (hist / "ex" / "x.csv").write_text("id;v;w\n1;a;x\n2;B;x\n")
    p = write_plan(hist, export(run) + "2024-02-15;p;ex/x.csv;new;\n")
    assert run("history", "rebuild", "--plan", p, "--clone", str(tmp_path / "c1"))[0] == 0
    c1 = tmp_path / "c1"
    monkeypatch.chdir(c1)
    plan = rows(export(run))
    text = plan_text(dict(e, action="drop") if e["source"].startswith("delivery:2024021") else e
                     for e in plan)
    (c1 / ".csvh/inbox/drop.csv").write_text(text)                   # drop the snapshot again
    code, _, err = run("history", "rebuild", "--plan", "drop.csv", "--clone",
                       str(tmp_path / "c2"))
    assert code == 0, err
    c2 = tmp_path / "c2"
    first, second = records(c2)
    assert json.loads(second.read_text())["command"] == "history rebuild"
    # the first record's commit was rewritten, and the second record says so
    rec1_commit = git("log", "-1", "--format=%H", "--", f".csvh/rebuilds/{first.name}",
                      cwd=c2).stdout.strip()
    assert any(m["new"] == rec1_commit for m in json.loads(second.read_text())["commits"])
    monkeypatch.chdir(c2)
    assert run("check")[0] == 0
    assert len(run("history", "rebuilds")[1].split("old tip")) == 3


def test_check_finds_tampered_and_unrecorded_rewrites(hist, run, tmp_path, monkeypatch):
    (hist / "ex" / "x.csv").write_text("id;v;w\n1;a;x\n2;B;x\n")
    p = write_plan(hist, export(run) + "2024-02-15;p;ex/x.csv;new;\n")
    assert run("history", "rebuild", "--plan", p, "--clone", str(tmp_path / "c"))[0] == 0
    c = tmp_path / "c"
    monkeypatch.chdir(c)
    record_commit = head(c)
    # rewrite the commit under the record with plain git: no record says so
    parent = git("commit-tree", "HEAD~1^{tree}", "-p", "HEAD~2", "-m", "reworded",
                 cwd=c).stdout.strip()
    rewritten = git("commit-tree", "HEAD^{tree}", "-p", parent, "-m", "csvh: rebuild record",
                    cwd=c).stdout.strip()
    git("reset", "-q", "--hard", rewritten, cwd=c)
    code, _, err = run("check")
    assert code == 1 and "its commit was rewritten without a rebuild record" in err
    # records are never changed afterwards
    git("reset", "-q", "--hard", record_commit, cwd=c)
    [plan_copy] = (c / ".csvh/rebuilds").glob("*.plan.csv")
    plan_copy.write_text(plan_copy.read_text() + "2024-02-20;p;ex/y.csv;new;\n")
    git("commit", "-qam", "edit the plan copy", cwd=c)
    code, _, err = run("check")
    assert code == 1 and "was changed or removed; rebuild records are never changed" in err
    # a record committed with a plan that doesn't match its hash
    git("reset", "-q", "--hard", "HEAD~2", cwd=c)
    git("checkout", "-q", record_commit, "--", ".csvh/rebuilds", cwd=c)
    plan_copy.write_text(plan_copy.read_text() + "2024-02-20;p;ex/y.csv;new;\n")
    git("add", ".csvh/rebuilds", cwd=c)
    git("commit", "-qm", "a record by hand", cwd=c)
    code, _, err = run("check")
    assert code == 1 and "doesn't match the recorded hash" in err


def test_backfill_into_a_clone_records_its_plan(hist, run, tmp_path, monkeypatch):
    (hist / "ex" / "x.csv").write_text("id;v;w\n1;a;x\n")
    (hist / "m.csv").write_text("date;file\n2024-02-15;ex/x.csv\n")
    code, out, err = run("backfill", "--manifest", "m.csv", "--clone", str(tmp_path / "c"))
    assert code == 0, err
    [rec_path] = records(tmp_path / "c")
    rec = json.loads(rec_path.read_text())
    assert rec["command"] == "backfill" and rec["plan"]["file"] == "m.csv"
    plan = rows(rec_path.with_suffix(".plan.csv").read_text())
    assert plan[-1]["source"] == "ex/x.csv" and plan[-1]["date"] == "2024-02-15T00:00:00Z"
    assert any(r["source"].startswith("delivery:") for r in plan)    # the exported history
    monkeypatch.chdir(tmp_path / "c")
    assert run("check")[0] == 0
