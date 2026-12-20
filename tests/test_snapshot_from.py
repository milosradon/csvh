"""snapshot --from REV: a table's state elsewhere as a snapshot delivery (docs/plan.md, 5)."""

import json
import shutil

import pytest

from conftest import git, make_table


def _branch_with_changes(repo, run):
    git("checkout", "-q", "-b", "cleanup", cwd=repo)
    (repo / "data" / "people.csv").write_text("id;name;age\n1;A;10\n3;c;30\n")
    git("commit", "--no-verify", "-qam", "clean up", cwd=repo)
    git("checkout", "-q", "main", cwd=repo)
    return git("rev-parse", "cleanup", cwd=repo).stdout.strip()


def test_snapshot_from_a_branch(repo, run):
    sha = _branch_with_changes(repo, run)
    code, out, err = run("snapshot", "--from", "cleanup")
    assert code == 0, err
    assert run("show")[1] == "age;id;name\n10;1;A\n30;3;c\n"
    # one parent: the branch isn't merged
    assert git("rev-list", "--parents", "-1", "HEAD", cwd=repo).stdout.split()[2:] == []
    msg = git("log", "-1", "--format=%B", cwd=repo).stdout
    assert msg.startswith("snapshot people from cleanup: +1 -1 ~1")
    assert f"Snapshot-From: {sha} (cleanup)" in msg
    trailer = git("log", "-1", "--format=%(trailers:key=Snapshot-From,valueonly)",
                  cwd=repo).stdout.strip()
    assert trailer == f"{sha} (cleanup)"
    rec = next((repo / ".csvh" / "deliveries" / "people").glob("*cleanup.json"))
    prov = json.loads(rec.read_text())["provenance"]
    assert prov["from"] == sha and prov["filename"] == "cleanup:data/people.csv"
    assert prov["label"] == "cleanup"
    assert f"from cleanup@{sha[:10]}" in run("log")[1]
    log = json.loads(run("log", "--format", "json")[1])
    assert log[0]["from"] == sha and "from" not in log[1]
    assert run("check")[0] == 0


def test_dry_run_and_date(repo, run):
    _branch_with_changes(repo, run)
    before = git("rev-parse", "HEAD", cwd=repo).stdout.strip()
    code, out, err = run("snapshot", "--from", "cleanup", "--dry")
    assert code == 0, err and "+1 -1 ~1" in out
    assert git("rev-parse", "HEAD", cwd=repo).stdout.strip() == before
    code, _, err = run("snapshot", "--from", "cleanup", "--date", "2099-01-01")
    assert code == 1 and "future" in err


def test_the_table_must_exist_there_alike(repo, run):
    git("checkout", "-q", "--orphan", "other", cwd=repo)
    git("rm", "-rq", "--cached", ".", cwd=repo)
    for p in list(repo.iterdir()):
        if p.name != ".git":
            shutil.rmtree(p) if p.is_dir() else p.unlink()
    (repo / "data").mkdir()
    make_table(run, "data/people.csv", "name", "id;name;age\n1;a;10\n")
    git("checkout", "-q", "-f", "main", cwd=repo)
    code, _, err = run("snapshot", "--from", "other")
    assert code == 1 and "defined differently" in err
    code, _, err = run("snapshot", "--from", "nope")
    assert code == 3 and "unknown revision" in err


def test_from_and_file_exclude_each_other(repo, run):
    for args in (("snapshot", "--from", "HEAD", "--file", "x.csv"), ("upsert", "--from", "HEAD")):
        with pytest.raises(SystemExit) as e:
            run(*args)
        assert e.value.code == 2
