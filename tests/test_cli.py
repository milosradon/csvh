from pathlib import Path

from conftest import git


def test_init_and_status_ignores_order(repo_dir, run):
    assert (repo_dir / ".csvh").is_dir()
    (repo_dir / "t.csv").write_text("name,id\nb,2\na,1\n")
    code, out, _ = run("status")
    assert code == 0 and "clean" in out
    assert "nothing to commit" in run("commit", "-m", "reorder")[1]


def test_row_ops_and_commit(repo_dir, run):
    assert run("insert", "id=3", "name=c")[0] == 0
    assert "modified: +1 -0 ~0 rows" in run("status")[1]
    assert run("commit", "-m", "add 3")[0] == 0
    code, _, err = run("insert", "id=3", "name=dup")
    assert code == 1 and "already exists" in err
    assert run("update", "id=1", "name=z", "-m", "rename")[0] == 0
    assert run("upsert", "id=9", "name=n", "-m", "up")[0] == 0
    assert run("delete", "id=2", "-m", "del")[0] == 0
    log = run("log")[1].splitlines()
    assert len(log) == 5
    assert "del" in log[0] and "[+0 -1 ~0 rows]" in log[0]
    assert "initial import" in log[-1]
    # physical order of the working file is preserved
    assert (repo_dir / "t.csv").read_text() == "id,name\n1,z\n3,c\n9,n\n"


def test_append_duplicate_rejected_at_commit(repo_dir, run):
    (repo_dir / "more.csv").write_text("name,id\nq,1\n")
    assert run("append", "--from", "more.csv")[0] == 0
    code, _, err = run("commit", "-m", "x")
    assert code == 1 and "duplicate key" in err


def test_branches_diff_and_switch(repo_dir, run):
    assert run("switch", "-c", "feat")[0] == 0
    run("update", "id=1", "name=z", "-m", "upd")
    out = run("diff", "main", "feat")[1]
    assert "~ id=1" in out and "'a' -> 'z'" in out
    branches = run("branch")[1]
    assert "* feat" in branches and "  main" in branches

    run("update", "id=2", "name=dirty")
    code, _, err = run("switch", "main")
    assert code == 1 and "uncommitted" in err
    assert run("switch", "main", "--force")[0] == 0
    assert (repo_dir / "t.csv").read_text() == "id,name\n1,a\n2,b\n"
    assert run("diff")[1] == ""


def test_checkout_old_revision(repo_dir, run):
    run("delete", "id=1", "-m", "del")
    assert run("checkout", "HEAD~1")[0] == 0
    assert "1,a" in (repo_dir / "t.csv").read_text()
    assert "+ id=1, name=a" in run("diff")[1]


def test_compare_histories(repo_dir, run):
    run("switch", "-c", "feat")
    run("insert", "id=3", "name=c", "-m", "f1")
    run("switch", "main")
    run("insert", "id=4", "name=d", "-m", "m1")
    run("insert", "id=3", "name=c", "-m", "m2")
    run("delete", "id=4", "-m", "m3")  # same content as feat's f1
    out = run("compare", "main", "feat")[1]
    assert "common history: 1 state(s)" in out
    assert "diverged: 3 later state(s) in main, 1 in feat" in out
    assert "same content reached on both sides" in out
    assert "final states have identical content" in out


def test_compare_with_other_repo(tmp_path, repo_dir, run, monkeypatch):
    other = tmp_path / "other"
    other.mkdir()
    (other / "t.csv").write_text("name,id\nb,2\na,1\n")  # same content, different order
    monkeypatch.chdir(other)
    monkeypatch.setenv("GIT_AUTHOR_NAME", "someone else")  # -> distinct commit ids
    run("init", "t.csv", "--key", "id")
    run("insert", "id=5", "name=e", "-m", "o1")
    monkeypatch.chdir(repo_dir)
    out = run("compare", "main", "main", "--repo", str(other))[1]
    assert "common history: 1 state(s)" in out and "different commits" in out
    assert "diverged: 0 later state(s) in main, 1 in" in out


def test_init_inside_outer_git_repo(tmp_path, monkeypatch, run):
    outer = tmp_path / "outer"
    (outer / "data").mkdir(parents=True)
    git("init", "-q", cwd=outer)
    (outer / "data" / "t.csv").write_text("id\n1\n")
    monkeypatch.chdir(outer / "data")
    assert run("init", "t.csv", "--key", "id")[0] == 0
    assert ".csvh/" in (outer / ".gitignore").read_text().splitlines()
    status = git("status", "--porcelain", "--untracked-files=all", cwd=outer)
    assert ".csvh" not in status and "data/t.csv" in status
    # re-init elsewhere does not duplicate the entry
    (outer / "u.csv").write_text("id\n1\n")
    monkeypatch.chdir(outer)
    run("init", "u.csv")
    assert (outer / ".gitignore").read_text().count(".csvh/") == 1


def test_init_new_table_with_columns(tmp_path, monkeypatch, run):
    monkeypatch.chdir(tmp_path)
    assert run("init", "new.csv", "--key", "id", "--columns", "id,v")[0] == 0
    assert Path("new.csv").read_text() == "id,v\n"
    code, _, err = run("init", "new.csv")
    assert code == 1 and "already exists" in err


def test_not_a_repo(tmp_path, monkeypatch, run):
    monkeypatch.chdir(tmp_path)
    code, _, err = run("status")
    assert code == 1 and "not inside a csvh repository" in err
