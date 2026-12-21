import json

import pytest

from conftest import git, make_table

from csvh.gitx import diff_parse_unified


def test_parse_unified():
    text = "diff --git a b\n--- a/x\n+++ b/x\n@@ -2 +2,2 @@\n-old\n+new\n+more\n@@ -5,0 +7 @@\n+add\n"
    h = diff_parse_unified(text)
    assert [(x.old_start, x.removed, x.new_start, x.added) for x in h] == \
        [(2, ("old",), 2, ("new", "more")), (5, (), 7, ("add",))]


def test_create(repo, run):
    lines = run("log")[1].splitlines()
    assert lines[-1].endswith("csvh: create table people  (create)") and "+0 -0 ~0" in lines[-1]
    assert "(delivery " in lines[0]
    assert [i["kind"] for i in json.loads(run("log", "--format", "json")[1])] == \
        ["delivery", "create"]
    log = git("log", "--format=%s", cwd=repo).stdout.splitlines()
    assert log[1] == "csvh: create table people" and log[0].startswith("snapshot ")
    assert git("show", "HEAD~1:data/people.csv").stdout == "age;id;name\n"     # empty
    assert git("show", "HEAD:data/people.csv").stdout == "age;id;name\n10;1;a\n20;2;b\n"
    assert "/data/people.csv filter=csvh diff=csvh" in (repo / ".gitattributes").read_text()
    assert "out/" in (repo / ".csvh/.gitignore").read_text()
    reg = json.loads((repo / ".csvh/tables.json").read_text())
    assert reg["tables"]["people"]["key"] == ["id"]
    assert reg["tables"]["people"]["columns"] == ["age", "id", "name"]
    assert (repo / ".git/hooks/pre-commit").exists() and (repo / ".git/hooks/pre-push").exists()
    assert git("config", "filter.csvh.smudge").stdout.strip() == "cat"


def test_create_like(repo, run):
    (repo / "ex.csv").write_text("sku;Pr\xe4is\nA;1\n", encoding="cp1252")
    code, _, err = run("create", "p.csv", "--key", "sku", "--like", "ex.csv")
    assert code == 1 and "--encoding" in err
    code, out, err = run("create", "p.csv", "--key", "sku", "--like", "ex.csv",
                         "--encoding", "cp1252")
    assert code == 0, err
    assert "created table p" in out and "csvh snapshot -t p" in out
    assert (repo / "p.csv").read_text() == "Pr\xe4is;sku\n"             # header only, UTF-8
    assert "ex.csv" not in git("show", "--name-only", "HEAD", cwd=repo).stdout


def test_create_errors(repo, run):
    (repo / "x.csv").write_text("a;b\n1;2\n")
    code, _, err = run("create", "x.csv", "--key", "a", "--columns", "a,b")
    assert code == 1 and "already exists" in err and "csvh snapshot" in err
    code, _, err = run("create", "data/p2.csv", "--key", "id", "--columns", "id,v",
                       "--name", "people")
    assert code == 1 and "already" in err
    code, _, err = run("create", "y.csv", "--key", "zz", "--columns", "a,b")
    assert code == 1 and "key column" in err
    code, _, err = run("create", "y.csv", "--key", "a", "--columns", "a,b,a")
    assert code == 1 and "duplicate column" in err
    code, _, err = run("create", "y.csv", "--key", "a", "--columns", "a,,b")
    assert code == 1 and "non-empty" in err
    code, _, err = run("create", "y.csv", "--key", "a", "--like", "nope.csv")
    assert code == 1 and "not found" in err
    assert not (repo / "y.csv").exists()
    assert git("status", "--porcelain", "--untracked-files=no", cwd=repo).stdout == ""


def test_reorder_is_clean(repo, run):
    (repo / "data/people.csv").write_text("name;age;id\nb;20;2\na;10;1\n")
    assert git("status", "--porcelain", cwd=repo).stdout == ""
    assert "people (data/people.csv): clean" in run("status")[1]


def test_diff_views_and_git_diff(repo, run):
    (repo / "data/people.csv").write_text("id;name;age\n1;a;11\n3;c;30\n")
    out = run("diff")[1]
    assert out.splitlines() == ["~ id=1  age: 10 -> 11", "- id=2  age=20, name=b",
                                "+ id=3  age=30, name=c"]
    assert run("diff", "--summary")[1] == "+1 -1 ~1\n"
    assert run("diff", "--format", "csv")[1] == \
        "age;id;name;_op\n11;1;a;update\n;2;;delete\n30;3;c;insert\n"
    assert json.loads(run("diff", "--format", "json")[1])[0]["cells"] == \
        [{"column": "age", "old": "10", "new": "11"}]
    gd = git("diff", cwd=repo).stdout
    assert "csvh diff data/people.csv" in gd and "~ id=1  age: 10 -> 11" in gd
    git("commit", "--no-verify", "-qam", "edit", cwd=repo)
    assert run("diff", "HEAD~1", "HEAD", "--summary")[1] == "+1 -1 ~1\n"


def test_invalid_working_file_status_and_commit(repo, run):
    (repo / "data/people.csv").write_text("id;name;age\n1;a;1\n1;b;2\n")
    assert git("status", "--porcelain", cwd=repo).returncode == 0    # status keeps working
    assert "invalid: duplicate key" in run("status")[1]
    p = git("commit", "-qam", "dup", cwd=repo, check=False)
    assert p.returncode != 0 and "pre-commit refused" in p.stderr
    assert git("log", "--format=%s", cwd=repo).stdout.count("\n") == 2


def test_log_show_trace_timeline(repo, run):
    (repo / "data/people.csv").write_text("id;name;age\n1;a;11\n3;c;30\n")
    git("commit", "--no-verify", "-qam", "edit", cwd=repo)
    log = run("log", "--changes")[1].splitlines()
    assert "+1 -1 ~1" in log[0] and "edit" in log[0]
    assert log[1].strip() == "~ id=1  age: 10 -> 11"
    assert run("show", "HEAD~1")[1] == "age;id;name\n10;1;a\n20;2;b\n"
    assert "age  id  name" in run("show", "--format", "table")[1]
    (repo / ".csvh/inbox").mkdir(exist_ok=True)
    (repo / ".csvh/inbox/keys.csv").write_text("id\n1\n")
    tr = run("trace", "--file", "keys.csv")[1].splitlines()     # found in the inbox
    assert len(tr) == 2 and "~ id=1  age: 10 -> 11" in tr[0] and "+ id=1" in tr[1]
    code, _, err = run("timeline", "-o", "tl.csv")
    assert code == 0 and "warning" not in err
    rows = (repo / ".csvh/out/tl.csv").read_text().splitlines()
    assert rows[0] == "age;id;name;_valid_from;_valid_to;_from_commit;_to_commit;_delivery"
    assert len(rows) == 1 + 4
    assert git("status", "--porcelain", cwd=repo).stdout == ""     # out/ and inbox/ ignored



def test_head_limits_log_and_trace(repo, run):
    for age in range(11, 41):                       # 30 more commits, each updates id=1
        (repo / "data/people.csv").write_text(f"id;name;age\n1;a;{age}\n2;b;20\n")
        git("commit", "--no-verify", "-qam", f"age {age}", cwd=repo)
    log = run("log")[1].splitlines()                # 32 commits; text shows the latest 27
    assert len(log) == 28 and "age 40" in log[0] and "age 14" in log[26]
    assert log[27] == "\u2026 5 older commits not shown (--head all shows them)"
    log = run("log", "--head", "2", "--changes")[1].splitlines()
    assert len(log) == 5 and "age 40" in log[0] and "age 39" in log[2]
    assert log[1].strip() == "~ id=1  age: 39 -> 40"
    assert len(run("log", "--head", "all")[1].splitlines()) == 32
    assert run("log", "--head", "0")[1] == "\u2026 32 older commits not shown (--head all shows them)\n"
    assert json.loads(run("log", "--format", "json", "--head", "0")[1]) == []
    assert len(run("log", "--head", "40")[1].splitlines()) == 32         # no note
    assert len(json.loads(run("log", "--format", "json")[1])) == 32      # json: all
    assert len(json.loads(run("log", "--format", "json", "--head", "3")[1])) == 3
    tr = run("trace", "--key", "1")[1].splitlines()  # 31 changes, newest first
    assert len(tr) == 28 and "age: 39 -> 40" in tr[0] and "age: 13 -> 14" in tr[26]
    assert tr[27] == "\u2026 4 older changes not shown (--head all shows them)"
    assert len(run("trace", "--key", "1", "--head", "all")[1].splitlines()) == 31
    assert run("trace", "--key", "1", "--format", "csv", "--head", "0")[1].count("\n") == 1
    tr = run("trace", "--key", "1", "--head", "1")[1].splitlines()
    assert tr[1] == "\u2026 30 older changes not shown (--head all shows them)"
    assert len(run("trace", "--key", "1", "--format", "csv")[1].splitlines()) == 1 + 31
    with pytest.raises(SystemExit) as e:
        run("log", "--head", "-1")
    assert e.value.code == 2
    git("config", "csvh.head", "3", cwd=repo)                     # the preferred default
    assert len(run("log")[1].splitlines()) == 4
    assert len(run("log", "--head", "all")[1].splitlines()) == 32
    assert len(json.loads(run("log", "--format", "json")[1])) == 32      # text only
    git("config", "csvh.head", "many", cwd=repo)
    code, _, err = run("log")
    assert code == 1 and "git config csvh.head is not a count or 'all': 'many'" in err


def test_cols_limits_the_table_format(repo, run):
    out = run("show", "--format", "table", "--cols", "1")[1].splitlines()
    assert out[0].split() == ["id"]                                 # the key always stays
    assert out[-1] == "\u2026 2 columns not shown (--cols all shows them)"
    out = run("show", "--format", "table", "--cols", "2")[1].splitlines()
    assert out[0].split() == ["age", "id"] and out[-1].startswith("\u2026 1 column not")
    out = run("show", "--format", "table")[1].splitlines()      # fit: no terminal, all
    assert out[0].split() == ["age", "id", "name"] and len(out) == 4
    assert run("show", "--format", "csv", "--cols", "1")[1] == "age;id;name\n10;1;a\n20;2;b\n"
    out = run("timeline", "--format", "table", "--cols", "0")[1].splitlines()
    assert out[0].split() == ["id", "_valid_from", "_valid_to", "_from_commit", "_to_commit",
                              "_delivery"]
    git("config", "csvh.cols", "1", cwd=repo)
    assert run("show", "--format", "table")[1].splitlines()[0].split() == ["id"]
    assert len(run("show", "--format", "table", "--cols", "all")[1].splitlines()) == 4
    git("config", "csvh.cols", "wide", cwd=repo)
    code, _, err = run("show", "--format", "table")
    assert code == 1 and "git config csvh.cols is not a count or 'fit' or 'all'" in err


def test_table_of_differences(repo, run):
    (repo / "data/people.csv").write_text("id;name;age\n1;a;11\n2;;20\n3;c;30\n")
    git("commit", "--no-verify", "-qam", "edit", cwd=repo)
    (repo / "data/people.csv").write_text("id;name;age\n2;;20\n3;c;30\n")
    git("commit", "--no-verify", "-qam", "drop 1", cwd=repo)
    out = run("diff", "HEAD~2", "HEAD~1", "--format", "table")[1].splitlines()
    assert out[0].split() == ["_op", "age", "id", "name"]
    assert out[2] == "update  10 -> 11  1"              # unchanged cells stay empty
    assert out[3] == "update            2   b -> ''"
    assert out[4].split() == ["insert", "30", "3", "c"] and len(out) == 5
    assert run("diff", "HEAD~2", "HEAD~1", "--format", "table", "--summary")[1] == "+1 -0 ~2\n"
    out = run("trace", "--key", "1", "--format", "table")[1].splitlines()
    assert out[0].split() == ["_commit", "_date", "_delivery", "_op", "age", "id", "name"]
    assert [r.split()[-4:] for r in out[2:]] == \
        [["delete", "11", "1", "a"], ["10", "->", "11", "1"], ["insert", "10", "1", "a"]]
    out = run("trace", "--key", "1", "--format", "table", "--head", "1")[1].splitlines()
    assert len(out) == 4 and out[3].startswith("\u2026 2 older changes not shown")
    # --cols keeps the key, the added columns and the changed ones
    out = run("diff", "HEAD~2", "HEAD~1", "--format", "table", "--cols", "0")[1].splitlines()
    assert out[0].split() == ["_op", "age", "id", "name"]
    out = run("diff", "HEAD~1", "HEAD", "--format", "table", "--cols", "0")[1].splitlines()
    assert out[0].split() == ["_op", "id"] and out[2].split() == ["delete", "1"]


def test_order_of_log_and_trace(repo, run):
    (repo / "data/people.csv").write_text("id;name;age\n1;a;11\n2;b;21\n")
    git("commit", "--no-verify", "-qam", "edit", cwd=repo)
    log = run("log", "--order", "asc")[1].splitlines()
    assert "(create)" in log[0] and "edit" in log[2]
    assert [i["subject"] for i in json.loads(run("log", "--format", "json", "--order", "asc",
                                                 "--head", "2")[1])][1] == "edit"
    tr = run("trace", "--key", "1", "--key", "2")[1].splitlines()      # desc by default
    assert [t.split()[3:5] for t in tr] == \
        [["~", "id=1"], ["~", "id=2"], ["+", "id=1"], ["+", "id=2"]]  # key order kept
    tr = run("trace", "--key", "1", "--key", "2", "--order", "asc")[1].splitlines()
    assert [t.split()[3:5] for t in tr] == \
        [["+", "id=1"], ["+", "id=2"], ["~", "id=1"], ["~", "id=2"]]
    tr = run("trace", "--key", "1", "--order", "asc", "--head", "1")[1].splitlines()
    assert "age: 10 -> 11" in tr[0] and tr[1].startswith("\u2026 1 older change")
    rows = run("trace", "--key", "1", "--format", "csv", "--order", "asc")[1].splitlines()
    assert rows[1].split(";")[3] == "insert" and rows[2].split(";")[3] == "update"


def test_trace_by_key(repo, run, monkeypatch):
    (repo / "data/people.csv").write_text("id;name;age\n1;a;11\n2;b;20\n3;c;30\n")
    git("commit", "--no-verify", "-qam", "edit", cwd=repo)
    code, out, err = run("trace", "--key", "1")
    assert code == 0, err
    tr = out.splitlines()
    assert len(tr) == 2 and "~ id=1  age: 10 -> 11" in tr[0] and "+ id=1" in tr[1]
    assert len(run("trace", "--key", "1", "--key", "3")[1].splitlines()) == 3
    assert len(run("trace", "--key", "1", "HEAD~1")[1].splitlines()) == 1  # with a revision
    code, _, err = run("trace")
    assert code == 1 and "needs --key or --file" in err
    code, _, err = run("trace", "--key", "1;x")
    assert code == 1 and "has key id; --key '1;x' gives 2 value(s)" in err
    # keys from stdin, combined with --key
    import io
    import sys

    class FakeStdin:
        buffer = io.BytesIO(b"id\n3\n")
    monkeypatch.setattr(sys, "stdin", FakeStdin)
    out = run("trace", "--file", "-", "--key", "2")[1]
    assert "id=3" in out and "id=2" in out and "id=1" not in out


def test_trace_by_composite_key(tmp_path, run, monkeypatch):
    d = tmp_path / "w"
    d.mkdir()
    git("init", "-q", "-b", "main", cwd=d)
    monkeypatch.chdir(d)
    make_table(run, "stock.csv", "site,sku", 'site;sku;qty\nZH;A-100;5\nBE;A-100;7\nZH;"B;1";2\n')
    out = run("trace", "--key", "ZH;A-100")[1]
    assert "site=ZH" in out and "BE" not in out
    assert "B;1" in run("trace", "--key", 'ZH;"B;1"')[1]              # quoted like csv
    code, _, err = run("trace", "--key", "ZH")
    assert code == 1 and "has key site, sku" in err and "separate them with ';'" in err


def test_show_errors_exit_codes(repo, run):
    code, _, err = run("show", "nosuchrev")
    assert code == 3 and "unknown revision" in err


def test_unignored_output_warns(repo, run):
    code, _, err = run("show", "-o", "./snapshot.csv")
    assert code == 0 and "may get committed" in err


def test_compare(repo, run):
    git("switch", "-qc", "feat", cwd=repo)
    (repo / "data/people.csv").write_text("id;name;age\n1;a;10\n2;b;20\n3;c;30\n")
    git("commit", "--no-verify", "-qam", "f1", cwd=repo)
    git("switch", "-q", "main", cwd=repo)
    out = run("compare", "main", "feat")[1]
    assert "common history: 2 state(s)" in out and "0 later state(s) in main, 1 in feat" in out


def test_mv_and_rm(repo, run):
    code, out, err = run("mv", "people/p.csv")
    assert code == 0, err
    assert (repo / "people/p.csv").exists() and not (repo / "data/people.csv").exists()
    assert "/people/p.csv filter=csvh diff=csvh" in (repo / ".gitattributes").read_text()
    assert git("status", "--porcelain", cwd=repo).stdout == ""
    assert len(run("log")[1].splitlines()) == 2          # moving doesn't change content
    code, _, _ = run("rm")
    assert code == 0 and "people/p.csv" not in (repo / ".gitattributes").read_text()
    assert "no tables yet" in run("status")[1]


def test_mv_refuses_uncommitted_changes(repo, run):
    (repo / "data/people.csv").write_text("id;name;age\n1;a;99\n")
    code, _, err = run("mv", "x.csv")
    assert code == 1 and "uncommitted changes" in err


def test_mv_rolls_back_when_commit_fails(repo, run):
    hook = repo / ".git/hooks/pre-commit"
    hook.write_text("#!/bin/sh\nexit 1\n")
    before = (repo / ".csvh/tables.json").read_text()
    code, _, err = run("mv", "moved.csv")
    assert code == 3 and "commit failed" in err
    assert (repo / "data/people.csv").exists() and not (repo / "moved.csv").exists()
    assert (repo / ".csvh/tables.json").read_text() == before
    assert git("status", "--porcelain", cwd=repo).stdout == ""


def test_check_and_pre_push(repo, run):
    assert run("check") == (0, "ok\n", "")
    (repo / "data/people.csv").write_text("id;name;age\n9;z;1\n9;y;2\n")
    git("-c", "filter.csvh.clean=cat", "commit", "-q", "--no-verify", "-am", "bad", cwd=repo)
    code, _, err = run("check")
    assert code == 1 and "duplicate key" in err
    head = git("rev-parse", "HEAD", cwd=repo).stdout.strip()
    line = f"refs/heads/main {head} refs/heads/main {'0' * 40}\n"
    p = git("hook", "run", "pre-push", "--to-stdin=/dev/stdin", "--", "origin", "url",
            cwd=repo, check=False, input=line)
    if "unknown option" in p.stderr or "usage" in p.stderr:       # old git: call directly
        import subprocess
        p = subprocess.run([str(repo / ".git/hooks/pre-push"), "origin", "url"], input=line,
                           capture_output=True, text=True, cwd=repo)
    assert p.returncode == 1 and "pre-push refused" in p.stderr


def test_constant_violation_detected(repo, run):
    reg = json.loads((repo / ".csvh/tables.json").read_text())
    reg["tables"]["people"]["key"] = ["name"]
    (repo / ".csvh/tables.json").write_text(json.dumps(reg))
    git("commit", "-q", "--no-verify", "-am", "rekey", cwd=repo)
    code, _, err = run("check")
    assert code == 4 and "key changed" in err


def test_missing_drivers_warning(repo, run):
    git("config", "--unset", "filter.csvh.clean", cwd=repo)
    assert "drivers not installed" in run("status")[2]
    assert run("install")[0] == 0
    assert "drivers not installed" not in run("status")[2]


def test_outside_git_and_v1_repo(tmp_path, monkeypatch, run):
    monkeypatch.chdir(tmp_path)
    code, _, err = run("status")
    assert code == 1 and "not inside a git repository" in err and "csvh init" in err
    git("init", "-q", cwd=tmp_path)
    (tmp_path / ".csvh").mkdir()
    (tmp_path / ".csvh/HEAD").write_text("ref: refs/heads/main\n")
    code, _, err = run("status")
    assert code == 1 and "v1 repository" in err


def test_timeline_of_a_range(repo, run):
    git("tag", "v1", cwd=repo)
    (repo / "data/people.csv").write_text("id;name;age\n1;a;11\n2;b;20\n")
    git("commit", "--no-verify", "-qam", "edit", cwd=repo)
    code, out, err = run("timeline", "v1..HEAD")
    assert code == 0, err
    rows = out.splitlines()
    v1 = git("rev-parse", "v1", cwd=repo).stdout.strip()
    head = git("rev-parse", "HEAD", cwd=repo).stdout.strip()
    # the versions open at v1 start there; id=1 changes inside the range
    assert len(rows) == 1 + 3
    assert rows[1].startswith("10;1;a;") and f";{v1};{head};" in rows[1]
    assert rows[2].startswith("11;1;a;") and f";{head};;" in rows[2]
    assert rows[3].startswith("20;2;b;") and f";{v1};;" in rows[3]


def test_timeline_closes_versions_when_the_file_is_removed(repo, run):
    git("rm", "-q", "data/people.csv", cwd=repo)
    git("commit", "-qm", "remove the file", cwd=repo)
    removed = git("rev-parse", "HEAD", cwd=repo).stdout.strip()
    (repo / "data").mkdir(exist_ok=True)
    (repo / "data/people.csv").write_text("id;name;age\n1;a;12\n")
    git("add", "data/people.csv", cwd=repo)
    git("commit", "-qm", "restore", cwd=repo)
    code, out, err = run("timeline")
    assert code == 0, err
    rows = out.splitlines()
    assert len(rows) == 1 + 3                          # 1;a;10, 1;a;12 and 2;b;20
    assert rows[1].startswith("10;1;a;") and f";{removed};" in rows[1]
    assert rows[3].startswith("20;2;b;") and f";{removed};" in rows[3]
    assert "remove the file" in run("log")[1]


def test_merge_commit_is_not_a_delivery(repo, run):
    git("checkout", "-qb", "b", cwd=repo)
    (repo / "u.csv").write_text("id;age\n1;11\n")
    assert run("upsert", "--file", "u.csv")[0] == 0
    git("checkout", "-q", "main", cwd=repo)
    (repo / "data/people.csv").write_text("id;name;age\n1;a;10\n2;b;21\n")
    git("commit", "--no-verify", "-qam", "edit on main", cwd=repo)
    git("merge", "-q", "--no-ff", "-m", "merge b", "b", cwd=repo)
    log = run("log")[1].splitlines()
    assert "merge b" in log[0] and "(merge)" in log[0]
    merge = git("rev-parse", "HEAD", cwd=repo).stdout.strip()
    rows = [r.split(";") for r in run("timeline")[1].splitlines()[1:]]
    merged = [r for r in rows if r[-3] == merge]
    assert merged and all(r[-1] == "" for r in merged)                       # no _delivery


def test_diff_driver_falls_back_on_invalid_utf8(repo, run, tmp_path):
    old, new = tmp_path / "old.csv", tmp_path / "new.csv"
    old.write_bytes(b"age;id;name\n10;1;a\n")
    new.write_bytes(b"age;id;name\n10;1;M\xfcller\n")
    code, out, _ = run("diff-driver", "data/people.csv", str(old), "x", "100644",
                       str(new), "y", "100644")
    assert code == 0
    assert "cannot compare as a table" in out and "not valid UTF-8" in out
