"""csvh merge: merging branches with deliveries (docs/plan.md, section 5d)."""

import json
import os

import pytest

from conftest import git


@pytest.fixture
def two(tmp_path, monkeypatch, run):
    """Table p (key id) with a January snapshot on main; branch side forks there."""
    d = tmp_path / "src"
    (d / "ex").mkdir(parents=True)
    git("init", "-q", "-b", "main", cwd=d)
    (d / ".gitignore").write_text("ex/\n")
    (d / "code.py").write_text("v1\n")
    git("add", ".gitignore", "code.py", cwd=d)
    git("commit", "-q", "-m", "work", cwd=d)
    monkeypatch.chdir(d)
    (d / "ex" / "jan.csv").write_text("id;v\n1;a\n2;b\n")
    assert run("create", "p.csv", "--key", "id", "--like", "ex/jan.csv")[0] == 0
    assert run("snapshot", "--file", "ex/jan.csv", "--date", "2024-01-31")[0] == 0
    git("branch", "side", cwd=d)
    return d


def deliver(run, d, command, text, date, name):
    (d / "ex" / name).write_text(text)
    code, out, err = run(command, "--file", f"ex/{name}", "--date", date)
    assert code == 0, err
    return out


def log_lines(run, *args):
    code, out, err = run("log", *args)
    assert code == 0, err
    return out.splitlines()


def head(d, rev="HEAD"):
    return git("rev-parse", rev, cwd=d).stdout.strip()


def test_in_place_merge_puts_both_branches_deliveries_on_the_first_parent_line(two, run):
    deliver(run, two, "upsert", "id;v\n3;c\n", "2024-02-15", "feb.csv")
    git("checkout", "-q", "side", cwd=two)
    deliver(run, two, "upsert", "id;v\n4;d\n", "2024-03-15", "mar.csv")
    (two / "side.txt").write_text("s\n")
    git("add", "side.txt", cwd=two)
    git("commit", "-q", "-m", "side work", cwd=two)
    side = head(two)
    git("checkout", "-q", "main", cwd=two)
    before = head(two)

    code, out, err = run("merge", "side")
    assert code == 0, err
    assert "merged" in out and "1 entry of side replayed at the tip" in out
    assert head(two, "HEAD^2") == side
    replayed = head(two, "HEAD^1")
    assert head(two, f"{replayed}^") == before               # appended, nothing rewritten
    assert (two / "side.txt").read_text() == "s\n"
    assert run("show")[1] == "id;v\n1;a\n2;b\n3;c\n4;d\n"
    # the merge commit changes no table compared with its first parent
    assert git("diff", "--name-only", "HEAD^1", "HEAD", cwd=two).stdout.split() == ["side.txt"]
    lines = log_lines(run)
    assert any("2024-03-15" in ln and "upsert" in ln for ln in lines)
    assert run("check")[0] == 0
    assert run("show", "--at", "2024-03-01")[1] == "id;v\n1;a\n2;b\n3;c\n"
    # merging again: nothing to do
    code, out, _ = run("merge", "side")
    assert code == 0 and "already up to date" in out


def test_merge_reports_what_a_snapshot_of_the_other_branch_sets_back(two, run):
    """docs/plan.md, 5d/5e: REV's snapshot replayed after this branch's delivery."""
    deliver(run, two, "upsert", "id;v\n1;A\n3;c\n", "2024-02-15", "feb.csv")
    git("checkout", "-q", "side", cwd=two)
    deliver(run, two, "snapshot", "id;v\n1;a\n2;B\n", "2024-03-15", "mar.csv")
    git("checkout", "-q", "main", cwd=two)

    code, out, err = run("merge", "side", "--dry")
    assert code == 0, err
    snap = next(ln.split("  ")[2] for ln in out.splitlines() if "  merged" in ln)
    assert f"    overrides {snap}: +0 -1 ~1" in out          # main's row 3 and cell 1
    code, out, err = run("merge", "side", "--dry", "--overrides")
    assert code == 0, err
    assert out.splitlines()[1:] == [f"p;id=1;{snap};cell;v;a;A;a",
                                    f"p;id=3;{snap};delete;;;;"]
    code, _, err = run("merge", "side", "--overrides")
    assert code == 1 and "--overrides needs --dry" in err


def test_replay_decides_a_snapshot_taken_from_another_branch(two, run):
    """docs/plan.md, 5d/5e: side took main's state, main changed since: patch or snapshot."""
    deliver(run, two, "upsert", "id;v\n1;A\n3;c\n", "2024-02-15", "feb.csv")
    git("checkout", "-q", "side", cwd=two)
    assert run("snapshot", "--from", "main", "--date", "2024-03-15")[0] == 0
    snap = max(p.stem for p in (two / ".csvh/deliveries/p").glob("*.json"))
    git("checkout", "-q", "main", cwd=two)
    deliver(run, two, "upsert", "id;v\n2;B\n", "2024-03-01", "mar.csv")

    code, _, err = run("merge", "side", "--dry")
    assert code == 1 and "is a snapshot taken from" in err and "--replay" in err, err
    code, _, err = run("merge", "side", "--replay", "nope=patch", "--dry")
    assert code == 1 and "no delivery of side to merge has that id" in err
    code, _, err = run("merge", "side", "--replay", f"{snap}=keep", "--dry")
    assert code == 1 and "must be patch or snapshot" in err
    code, out, err = run("merge", "side", "--replay", f"{snap[:20]}=patch")
    assert code == 0, err
    assert run("show")[1] == "id;v\n1;A\n2;B\n3;c\n"            # main's March change stays
    assert json.loads((two / f".csvh/deliveries/p/{snap}.json").read_text())["command"] == \
        "patch"
    assert run("check")[0] == 0


def test_fast_forward(two, run):
    git("checkout", "-q", "side", cwd=two)
    deliver(run, two, "upsert", "id;v\n3;c\n", "2024-02-15", "feb.csv")
    side = head(two)
    git("checkout", "-q", "main", cwd=two)
    code, out, err = run("merge", "side")
    assert code == 0, err and "fast-forward" in out
    assert head(two) == side


def test_dry_run_moves_nothing(two, run):
    deliver(run, two, "upsert", "id;v\n3;c\n", "2024-02-15", "feb.csv")
    git("checkout", "-q", "side", cwd=two)
    deliver(run, two, "upsert", "id;v\n4;d\n", "2024-03-15", "mar.csv")
    git("checkout", "-q", "main", cwd=two)
    before = head(two)
    code, out, err = run("merge", "side", "--dry")
    assert code == 0, err
    assert "merged  +1 -0 ~0" in out and "dry run" in out
    assert head(two) == before and not (two / ".git" / "MERGE_HEAD").exists()


def test_strict_failure_aborts_without_changes(two, run):
    git("checkout", "-q", "side", cwd=two)
    deliver(run, two, "insert", "id;v\n3;side\n", "2024-03-15", "s.csv")
    git("checkout", "-q", "main", cwd=two)
    deliver(run, two, "insert", "id;v\n3;main\n", "2024-02-15", "m.csv")
    before = head(two)
    code, _, err = run("merge", "side")
    assert code == 1
    assert "cannot merge" in err and "key" in err and "3" in err
    assert head(two) == before
    assert not (two / ".git" / "MERGE_HEAD").exists()
    assert git("status", "--porcelain", "--untracked-files=no", cwd=two).stdout == ""


def test_cell_changed_by_hand_on_both_sides_aborts(two, run):
    (two / "p.csv").write_text("id;v\n1;MAIN\n2;b\n")
    git("commit", "--no-verify", "-qam", "main hand edit", cwd=two)
    git("checkout", "-q", "side", cwd=two)                # later than main's: in place
    (two / "p.csv").write_text("id;v\n1;SIDE\n2;b\n")
    git("commit", "--no-verify", "-qam", "side hand edit", cwd=two)
    git("checkout", "-q", "main", cwd=two)
    code, _, err = run("merge", "side")
    assert code == 1 and "conflict" in err and "column v" in err


def test_merging_back_and_forth_skips_what_is_applied(two, run):
    git("checkout", "-q", "side", cwd=two)
    deliver(run, two, "upsert", "id;v\n4;d\n", "2024-03-15", "s.csv")
    git("checkout", "-q", "main", cwd=two)
    deliver(run, two, "upsert", "id;v\n3;c\n", "2024-02-15", "m.csv")
    # side catches up with main first: main's February delivery lies before side's March one
    git("checkout", "-q", "side", cwd=two)
    deliver(run, two, "upsert", "id;v\n5;e\n", "2024-04-15", "s2.csv")
    code, _, err = run("merge", "main")
    assert code == 1 and "--clone" in err
    git("checkout", "-q", "main", cwd=two)
    code, out, err = run("merge", "side")
    assert code == 0, err
    # now side merges main: everything of main's is either side's own or already applied
    git("checkout", "-q", "side", cwd=two)
    code, out, err = run("merge", "main")
    assert code == 0, err
    assert "fast-forward" in out
    assert run("check")[0] == 0


def test_already_applied_deliveries_are_skipped(two, run):
    git("checkout", "-q", "side", cwd=two)
    deliver(run, two, "upsert", "id;v\n4;d\n", "2024-03-15", "s.csv")
    git("checkout", "-q", "main", cwd=two)
    code, _, err = run("merge", "side")                  # fast-forward
    assert code == 0, err
    deliver(run, two, "upsert", "id;v\n5;e\n", "2024-04-15", "m.csv")
    git("checkout", "-q", "side", cwd=two)
    (two / "x.txt").write_text("x\n")
    git("add", "x.txt", cwd=two)
    git("commit", "-q", "-m", "side code", cwd=two)
    code, out, err = run("merge", "main")
    assert code == 0, err
    assert "merged" in out
    git("checkout", "-q", "main", cwd=two)
    deliver(run, two, "upsert", "id;v\n6;f\n", "2024-05-15", "m2.csv")
    code, out, err = run("merge", "side")
    assert code == 0, err
    assert "already applied" in out and run("check")[0] == 0


def test_an_entry_before_the_last_commit_needs_a_clone(two, run, tmp_path):
    git("checkout", "-q", "side", cwd=two)
    deliver(run, two, "upsert", "id;v\n4;d\n", "2024-02-10", "s.csv")
    (two / "side.txt").write_text("s\n")
    git("add", "side.txt", cwd=two)
    git("commit", "-q", "-m", "side work", cwd=two)
    git("checkout", "-q", "main", cwd=two)
    deliver(run, two, "upsert", "id;v\n3;c\n", "2024-03-15", "m.csv")
    before = head(two)
    code, _, err = run("merge", "side")
    assert code == 1 and "--clone" in err and head(two) == before
    c = tmp_path / "c"
    code, out, err = run("merge", "side", "--clone", str(c))
    assert code == 0, err
    assert head(two) == before                            # this repository didn't change
    assert git("rev-parse", "HEAD^2", cwd=c).stdout.strip() == head(two, "side")
    rec = sorted((c / ".csvh" / "rebuilds").glob("*.json"))
    assert len(rec) == 1 and json.loads(rec[0].read_text())["command"] == "merge"
    assert (c / "side.txt").read_text() == "s\n"
    os.chdir(c)
    assert run("show", "--at", "2024-02-20")[1] == "id;v\n1;a\n2;b\n4;d\n"
    assert run("show")[1] == "id;v\n1;a\n2;b\n3;c\n4;d\n"
    assert run("check")[0] == 0
    dates = [ln[:10] for ln in log_lines(run) if ln[:2] == "20"]
    assert dates == sorted(dates)


def test_a_replay_that_reproduces_the_other_branch_needs_no_merge_commit(two, run, tmp_path):
    git("checkout", "-q", "side", cwd=two)
    deliver(run, two, "upsert", "id;v\n4;d\n", "2024-02-10", "s.csv")
    side = head(two)
    git("checkout", "-q", "main", cwd=two)
    deliver(run, two, "upsert", "id;v\n3;c\n", "2024-03-15", "m.csv")
    c = tmp_path / "c"
    code, out, err = run("merge", "side", "--clone", str(c))
    assert code == 0, err
    assert "no merge commit is needed" in out
    assert git("rev-parse", "HEAD~2", cwd=c).stdout.strip() == side     # under m, record


def test_a_table_created_on_the_other_branch(two, run):
    git("checkout", "-q", "side", cwd=two)
    (two / "ex" / "q.csv").write_text("k;w\n1;x\n")
    assert run("create", "q.csv", "--key", "k", "--like", "ex/q.csv")[0] == 0
    assert run("snapshot", "-t", "q", "--file", "ex/q.csv", "--date", "2024-02-01")[0] == 0
    git("checkout", "-q", "main", cwd=two)
    deliver(run, two, "upsert", "id;v\n3;c\n", "2024-02-15", "m.csv")
    code, out, err = run("merge", "side")
    assert code == 0, err
    assert "new table q" in out
    assert run("show", "-t", "q")[1] == "k;w\n1;x\n"
    assert any("snapshot" in ln for ln in log_lines(run, "-t", "q"))
    assert run("check")[0] == 0


def test_plain_git_merge_with_deliveries_is_refused(two, run):
    git("checkout", "-q", "side", cwd=two)
    deliver(run, two, "upsert", "id;v\n4;d\n", "2024-03-15", "s.csv")
    git("checkout", "-q", "main", cwd=two)
    deliver(run, two, "upsert", "id;v\n3;c\n", "2024-02-15", "m.csv")
    p = git("merge", "--no-edit", "side", cwd=two)           # git can't be stopped ...
    assert "not on the first-parent line" in p.stderr and "git reset --keep HEAD^" in p.stderr
    code, out, err = run("check")                             # ... but check reports it
    assert code == 1 and "not on the first-parent line" in out + err
    git("reset", "-q", "--keep", "HEAD^", cwd=two)
    code, _, err = run("merge", "side")
    assert code == 0, err
    assert run("check")[0] == 0


def test_plain_git_merge_with_hand_edits_only_is_fine(two, run):
    git("checkout", "-q", "side", cwd=two)
    (two / "p.csv").write_text("id;v\n1;a\n2;SIDE\n")
    git("commit", "--no-verify", "-qam", "side hand edit", cwd=two)
    git("checkout", "-q", "main", cwd=two)
    deliver(run, two, "upsert", "id;v\n3;c\n", "2024-02-15", "m.csv")
    git("merge", "--no-edit", "side", cwd=two)
    assert run("check")[0] == 0


def test_conflicts_in_other_files_leave_the_merge_in_progress(two, run):
    git("checkout", "-q", "side", cwd=two)
    deliver(run, two, "upsert", "id;v\n4;d\n", "2024-03-15", "s.csv")
    (two / "code.py").write_text("side\n")
    git("commit", "-qam", "side code", cwd=two)
    git("checkout", "-q", "main", cwd=two)
    (two / "code.py").write_text("main\n")
    git("commit", "-qam", "main code", cwd=two)
    code, _, err = run("merge", "side")
    assert code == 1 and "code.py" in err and "git commit" in err
    assert (two / ".git" / "MERGE_HEAD").exists()
    (two / "code.py").write_text("both\n")
    git("add", "code.py", cwd=two)
    git("commit", "-q", "--no-edit", cwd=two)
    assert run("show")[1] == "id;v\n1;a\n2;b\n4;d\n"
    assert run("check")[0] == 0
