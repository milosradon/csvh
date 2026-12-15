import subprocess

from conftest import git


def test_standalone_workflow(tmp_path, monkeypatch, run):
    d = tmp_path / "plain"
    d.mkdir()
    monkeypatch.chdir(d)
    code, out, err = run("init")
    assert code == 0, err
    assert (d / ".csvh/git/HEAD").exists()
    assert "git/" in (d / ".csvh/.gitignore").read_text()
    assert (d / ".csvh/inbox").is_dir()
    assert (d / ".csvh/git/hooks/pre-commit").exists()

    (d / "t.csv").write_text("id;v\n2;b\n1;a\n")
    code, out, err = run("add", "t.csv", "--key", "id")
    assert code == 0, err
    assert "standalone" in run("status")[1]

    # plain git doesn't see a repository here; csvh git does
    assert subprocess.run(["git", "status"], cwd=d, capture_output=True).returncode != 0
    assert run("git", "status", "--porcelain")[:2] == (0, "")   # .csvh/git itself is ignored

    # edits are committed through `csvh git`; filter and hooks work
    (d / "t.csv").write_text("v;id\nA;1\nb;2\n")
    assert run("git", "commit", "-qam", "edit")[0] == 0
    assert "~ id=1  v: a -> A" in run("log", "--changes")[1]
    (d / "t.csv").write_text("id;v\n1;x\n1;y\n")
    code, _, err = run("git", "commit", "-qam", "dup")
    assert code != 0 and "pre-commit refused" in err
    run("git", "checkout", "--", "t.csv")
    assert run("check")[0] == 0


def test_init_inside_git_repo_prepares_csvh_dir(tmp_path, monkeypatch, run):
    git("init", "-q", "-b", "main", cwd=tmp_path)
    (tmp_path / "sub").mkdir()
    monkeypatch.chdir(tmp_path / "sub")               # .csvh/ goes to the top level
    code, out, err = run("init")
    assert code == 0, err
    assert "prepared" in out and "registered the csvh filter" in out
    assert not (tmp_path / ".csvh/git").exists()
    assert (tmp_path / ".csvh/inbox").is_dir()
    assert (tmp_path / ".csvh/.gitignore").read_text() == "conflicts/\ninbox/\nout/\ngit/\n"
    assert git("rev-parse", "--verify", "HEAD", cwd=tmp_path, check=False).returncode != 0
    (tmp_path / ".csvh/inbox/x.csv").write_text("id\n1\n")
    assert git("check-ignore", "-q", ".csvh/inbox/x.csv", cwd=tmp_path).returncode == 0
    # again: harmless, keeps the user's own lines
    (tmp_path / ".csvh/.gitignore").write_text("mine/\n")
    assert run("init")[0] == 0
    assert (tmp_path / ".csvh/.gitignore").read_text().startswith("mine/\nconflicts/")
    # the first table commits the ignore file
    (tmp_path / "t.csv").write_text("id\n1\n")
    monkeypatch.chdir(tmp_path)
    assert run("add", "t.csv", "--key", "id")[0] == 0
    assert ".csvh/.gitignore" in git("ls-files", cwd=tmp_path).stdout


def test_init_refuses_v1_repo_inside_git(tmp_path, monkeypatch, run):
    git("init", "-q", cwd=tmp_path)
    (tmp_path / ".csvh").mkdir()
    (tmp_path / ".csvh/HEAD").write_text("ref: refs/heads/master\n")
    monkeypatch.chdir(tmp_path)
    code, _, err = run("init")
    assert code == 1 and "v1 repository" in err


def test_init_twice(tmp_path, monkeypatch, run):
    monkeypatch.chdir(tmp_path)
    assert run("init")[0] == 0
    code, _, err = run("init")
    assert code == 1 and "already exists" in err


def test_subdirectory_finds_standalone_root(tmp_path, monkeypatch, run):
    monkeypatch.chdir(tmp_path)
    run("init")
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub/t.csv").write_text("id\n1\n")
    monkeypatch.chdir(tmp_path / "sub")
    code, out, err = run("add", "t.csv", "--key", "id")
    assert code == 0, err
    assert "sub/t.csv" in run("tables")[1]
