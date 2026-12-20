import pytest

from csvh.algebra import (ChangeSetError, Schema, rows_merge, rows_merge_apply_resolutions,
                          rows_merge_conflict_table, rows_merge_read_resolutions)
from conftest import git

S = Schema(("age", "id", "name"), ("id",))
HDR = ("id", "_kind", "_column", "_base", "_ours", "_theirs", "_resolved")


def test_resolutions_unit():
    rows = [("1", "cell", "age", "10", "11", "12", "theirs"),
            ("2", "cell", "name", "b", "x", "y", "=z"),
            ("3", "delete-modify", "", "", "delete", "keep", "ours"),
            ("4", "add-add", "name", "", "p", "q", "=")]
    res = rows_merge_read_resolutions(S, HDR, rows)
    table = [("10", "1", "a"), ("20", "2", "x"), ("30", "3", "c"), ("40", "4", "p")]
    assert list(rows_merge_apply_resolutions(S, table, res)) == \
        [("12", "1", "a"), ("20", "2", "z"), ("40", "4", "")]
    with pytest.raises(ChangeSetError, match="1 conflict"):
        rows_merge_read_resolutions(S, HDR, [("1", "cell", "age", "10", "11", "12", "")])
    assert rows_merge_read_resolutions(S, HDR, [("1", "cell", "age", "10", "11", "12", "")],
                            side="ours").edits == {("1",): {0: "11"}}
    with pytest.raises(ChangeSetError, match="must be ours, theirs, base, or =<value>"):
        rows_merge_read_resolutions(S, HDR, [("1", "cell", "age", "10", "11", "12", "13")])
    with pytest.raises(ChangeSetError, match="keep, delete"):
        rows_merge_read_resolutions(S, HDR,
                                    [("3", "delete-modify", "", "", "delete", "keep", "=1")])
    with pytest.raises(ChangeSetError, match="no row with key"):
        list(rows_merge_apply_resolutions(S, [], rows_merge_read_resolutions(S, HDR, rows[:1])))


def test_conflict_table_roundtrip():
    conflicts = []
    list(rows_merge(S, [("10", "1", "a")], [("11", "1", "a")], [("12", "1", "a")], conflicts))
    header, rows = rows_merge_conflict_table(S, conflicts)
    assert header == HDR
    assert list(rows) == [("1", "cell", "age", "10", "11", "12", "")]


# ---- integration --------------------------------------------------------------------

def commit_table(repo, text, msg):
    (repo / "data/people.csv").write_text(text)
    git("commit", "--no-verify", "-qam", msg, cwd=repo)


def branches(repo, ours, theirs):
    """feature gets `theirs`, main gets `ours`; returns to main."""
    git("checkout", "-qb", "feature", cwd=repo)
    commit_table(repo, theirs, "theirs")
    git("checkout", "-q", "main", cwd=repo)
    commit_table(repo, ours, "ours")


def merge(repo):
    return git("merge", "-q", "--no-edit", "feature", cwd=repo, check=False)


def table(repo):
    return (repo / "data/people.csv").read_text()


def test_adjacent_rows_merge_by_key(repo, run):
    # git's line merge conflicts on adjacent lines; the key-aware merge doesn't
    branches(repo, "id;name;age\n1;a;11\n2;b;20\n", "id;name;age\n1;a;10\n2;b;21\n")
    p = merge(repo)
    assert p.returncode == 0, p.stderr
    assert "merged data/people.csv by key" in p.stderr
    assert table(repo) == "age;id;name\n11;1;a\n21;2;b\n"
    assert run("check")[0] == 0


def test_disjoint_changes_merge_by_lines(repo):
    git("checkout", "-qb", "feature", cwd=repo)
    commit_table(repo, "id;name;age\n1;a;10\n2;b;20\n9;z;90\n", "theirs")
    git("checkout", "-q", "main", cwd=repo)
    commit_table(repo, "id;name;age\n0;o;0\n1;a;10\n2;b;20\n", "ours")
    p = merge(repo)
    assert p.returncode == 0 and "by key" not in p.stderr
    assert table(repo) == "age;id;name\n0;0;o\n10;1;a\n20;2;b\n90;9;z\n"


def test_cell_conflict_and_resolve(repo, run):
    branches(repo, "id;name;age\n1;a;11\n2;b;20\n", "id;name;age\n1;a;12\n2;b;20\n")
    p = merge(repo)
    assert p.returncode != 0 and "1 conflict(s)" in p.stderr
    cf = repo / ".csvh/conflicts/people.csv"
    assert cf.read_text() == ("id;_kind;_column;_base;_ours;_theirs;_resolved\n"
                              "1;cell;age;10;11;12;\n")
    # the result equals our version, so git leaves the working file as it was
    assert table(repo) == "id;name;age\n1;a;11\n2;b;20\n"
    assert "unresolved conflicts" in run("status")[1]
    # staging the table by hand doesn't get around the conflict file
    git("add", "data/people.csv", cwd=repo)
    c = git("commit", "-qm", "merge", cwd=repo, check=False)
    assert c.returncode != 0 and "unresolved merge conflicts" in c.stderr
    # deliveries wait too
    (repo / "u.csv").write_text("id;age\n2;3\n")
    code, _, err = run("upsert", "--file", "u.csv")
    assert code == 1 and "unresolved merge conflicts" in err
    # undecided conflicts are an error
    code, _, err = run("resolve")
    assert code == 1 and "no _resolved value" in err
    cf.write_text(cf.read_text().replace("12;\n", "12;=15\n"))
    code, out, err = run("resolve", "-t", "people")
    assert code == 0, err
    assert "resolved 1 conflict(s)" in out and not cf.exists()
    assert table(repo) == "age;id;name\n15;1;a\n20;2;b\n"
    git("commit", "-qm", "merge", cwd=repo)
    assert git("show", "HEAD:data/people.csv", cwd=repo).stdout == table(repo)
    assert run("check")[0] == 0


def test_delete_modify_theirs(repo, run):
    branches(repo, "id;name;age\n1;a;11\n2;b;20\n", "id;name;age\n2;b;20\n")
    assert merge(repo).returncode != 0
    assert "1;delete-modify;;;keep;delete;" in (repo / ".csvh/conflicts/people.csv").read_text()
    assert run("resolve", "--theirs")[0] == 0
    assert table(repo) == "age;id;name\n20;2;b\n"
    git("commit", "-qm", "merge", cwd=repo)


def test_aborted_merge_leaves_stale_file(repo, run):
    branches(repo, "id;name;age\n1;a;11\n2;b;20\n", "id;name;age\n1;a;12\n2;b;20\n")
    merge(repo)
    git("merge", "--abort", cwd=repo)
    assert "leftover conflict file" in run("status")[1]
    (repo / "u.csv").write_text("id;age\n2;3\n")
    assert run("upsert", "--file", "u.csv")[0] == 0       # a stale file doesn't block
    code, out, _ = run("resolve")
    assert code == 0 and "removed the leftover conflict file" in out
    assert not (repo / ".csvh/conflicts/people.csv").exists()


def test_driver_merges_unreadable_table_as_text(repo, run, tmp_path):
    base, ours, theirs = (tmp_path / n for n in ("o", "a", "b"))
    base.write_text("age;id;name\n10;1;a\n")
    ours.write_text("id;name;age\n1;a;11\n")          # not canonical
    theirs.write_text("age;id;name\n12;1;a\n")
    code, _, err = run("merge-driver", str(base), str(ours), str(theirs), "data/people.csv")
    assert code == 1 and "merged as text" in err and "not canonical" in err
    assert "<<<<<<< ours" in ours.read_text()


def test_driver_leaves_other_files_to_git(repo, run, tmp_path):
    base, ours, theirs = (tmp_path / n for n in ("o", "a", "b"))
    base.write_text("x\n1\n2\n3\ny\n")
    ours.write_text("X\n1\n2\n3\ny\n")
    theirs.write_text("x\n1\n2\n3\nY\n")
    assert run("merge-driver", str(base), str(ours), str(theirs), "notes.txt")[0] == 0
    assert ours.read_text() == "X\n1\n2\n3\nY\n"
