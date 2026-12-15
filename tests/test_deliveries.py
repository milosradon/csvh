import json

from conftest import git


def write(repo, name, text):
    (repo / name).write_text(text)
    return name


def head_table(repo):
    return git("show", "HEAD:data/people.csv", cwd=repo).stdout


def test_upsert_delivery_is_one_commit_with_record(repo, run):
    write(repo, "u.csv", "id;age\n1;11\n3;30\n")
    code, out, err = run("upsert", "--file", "u.csv", "--label", "supplier")
    assert code == 0, err
    assert "+1 -0 ~1" in out
    assert head_table(repo) == "age;id;name\n11;1;a\n20;2;b\n30;3;\n"
    files = git("show", "--name-only", "--format=", "HEAD", cwd=repo).stdout.split()
    assert "data/people.csv" in files and len(files) == 3       # table, record, keys file
    rec_path = next(f for f in files if f.endswith(".json"))
    rec = json.loads((repo / rec_path).read_text())
    assert rec["command"] == "upsert" and rec["keys"] == "listed"
    assert rec_path.endswith("-supplier.json")
    # the working file is now the canonical new state
    assert (repo / "data/people.csv").read_text() == head_table(repo)
    assert git("status", "--porcelain", "--untracked-files=no", cwd=repo).stdout == ""


def test_row_commands_and_strictness(repo, run):
    write(repo, "i.csv", "id;name\n1;dup\n")
    code, _, err = run("insert", "--file", "i.csv")
    assert code == 1 and "key already exists" in err
    assert git("log", "--format=%s", cwd=repo).stdout.count("\n") == 1   # nothing committed
    write(repo, "i.csv", "id;name\n7;g\n")
    assert run("append", "--file", "i.csv")[0] == 0                       # alias of insert
    write(repo, "u.csv", "id;name\n9;x\n")
    code, _, err = run("update", "--file", "u.csv")
    assert code == 1 and "no row with key" in err
    write(repo, "d.csv", "id\n2\n")
    assert run("delete", "--file", "d.csv")[0] == 0
    write(repo, "op.csv", "id;name;_op\n1;z;update\n")
    code, _, err = run("upsert", "--file", "op.csv")
    assert code == 1 and "only allowed with apply" in err
    assert run("apply", "--file", "op.csv")[0] == 0
    assert head_table(repo) == "age;id;name\n10;1;z\n;7;g\n"


def test_snapshot(repo, run):
    write(repo, "s.csv", "name;age;id\nA;1;1\nc;3;3\n")
    assert run("snapshot", "--file", "s.csv")[0] == 0
    assert head_table(repo) == "age;id;name\n1;1;A\n3;3;c\n"
    write(repo, "bad.csv", "id;name\n1;a\n")
    code, _, err = run("snapshot", "--file", "bad.csv")
    assert code == 1 and "missing column" in err


def test_dry_run_writes_nothing(repo, run):
    write(repo, "u.csv", "id;age\n1;11\n")
    code, out, _ = run("upsert", "--file", "u.csv", "--dry")
    assert code == 0
    assert out.splitlines() == ["~ id=1  age: 10 -> 11", "+0 -0 ~1  (dry run: nothing written)"]
    assert run("upsert", "--file", "u.csv", "--dry", "--summary")[1].startswith("+0 -0 ~1")
    assert git("log", "--format=%s", cwd=repo).stdout.count("\n") == 1
    assert not (repo / ".csvh/deliveries").exists()
    write(repo, "i.csv", "id\n1\n")
    assert run("insert", "--file", "i.csv", "--dry")[0] == 1                 # same exit code


def test_delivery_needs_clean_table(repo, run):
    (repo / "data/people.csv").write_text("id;name;age\n1;a;99\n")
    write(repo, "u.csv", "id;age\n1;11\n")
    code, _, err = run("upsert", "--file", "u.csv")
    assert code == 1 and "uncommitted changes" in err


def test_delivery_show_rebuilds_delivered_rows(repo, run):
    # a full copy that changes one row: delivered 2 rows, effective 1
    write(repo, "full.csv", "id;name;age\n1;a;10\n2;b;21\n")
    run("upsert", "--file", "full.csv")
    rec = json.loads(next((repo / ".csvh/deliveries/people").glob("*.json")).read_text())
    assert rec["keys"] == "all"
    name = next((repo / ".csvh/deliveries/people").glob("*.json")).stem
    assert run("delivery", "show", name[:20])[1] == "age;id;name\n10;1;a\n21;2;b\n"
    assert run("diff", "HEAD~1", "HEAD")[1] == "~ id=2  age: 20 -> 21\n"
    log = run("log")[1].splitlines()
    assert f"(delivery {name})" in log[0] and "(edit)" in log[1]


def test_identical_copy_is_logged(repo, run):
    write(repo, "same.csv", "id;name;age\n1;a;10\n2;b;20\n")
    assert run("upsert", "--file", "same.csv")[0] == 0
    first = run("log")[1].splitlines()[0]
    assert "+0 -0 ~0" in first and "delivery" in first


def test_inbox_and_stdin(repo, run, monkeypatch):
    inbox = repo / ".csvh/inbox"
    inbox.mkdir(exist_ok=True)
    (inbox / "drop.csv").write_text("id;age\n1;12\n")
    assert run("upsert", "--file", "drop.csv")[0] == 0
    assert not (inbox / "drop.csv").exists() and (inbox / "applied/drop.csv").exists()
    import io
    import sys

    class FakeStdin:
        buffer = io.BytesIO(b"id\n2\n")
    monkeypatch.setattr(sys, "stdin", FakeStdin)
    assert run("delete", "--file", "-")[0] == 0
    # the record added by the last commit: names sort by hash within the same second
    added = git("show", "--name-only", "--format=", "HEAD", cwd=repo).stdout.split()
    [path] = [f for f in added if f.startswith(".csvh/deliveries/") and f.endswith(".json")]
    rec = json.loads((repo / path).read_text())
    assert rec["provenance"]["filename"] == "stdin"


def test_check_verifies_deliveries(repo, run):
    write(repo, "u.csv", "id;age\n1;11\n")
    run("upsert", "--file", "u.csv")
    assert run("check")[0] == 0
    # tamper: change the table in a later commit that also adds a fake delivery record
    rec = next((repo / ".csvh/deliveries/people").glob("*.json"))
    fake = rec.with_name("20990101T000000Z-000000-fake.json")
    fake.write_text(rec.read_text())
    (repo / "data/people.csv").write_text("id;name;age\n1;a;11\n2;b;99\n")
    git("add", "-A", cwd=repo)
    git("commit", "-qm", "tampered", cwd=repo)
    code, _, err = run("check")
    assert code == 1 and "delivery 20990101T000000Z-000000-fake" in err


def test_trace_and_timeline_name_deliveries(repo, run):
    write(repo, "u.csv", "id;age\n1;11\n")
    run("upsert", "--file", "u.csv")
    name = next((repo / ".csvh/deliveries/people").glob("*.json")).stem
    write(repo, ".csvh/inbox/k.csv", "id\n1\n") if (repo / ".csvh/inbox").exists() else None
    (repo / "keys.csv").write_text("id\n1\n")
    assert f"(delivery {name})" in run("trace", "--file", "keys.csv")[1]
    tl = run("timeline")[1].splitlines()
    assert tl[2].endswith(f";{name}")                  # version 11;1;a came from the delivery


def test_keep_originals(tmp_path, run, monkeypatch):
    work = tmp_path / "w"
    work.mkdir()
    git("init", "-q", "-b", "main", cwd=work)
    (work / "t.csv").write_text("id;v\n1;a\n")
    monkeypatch.chdir(work)
    assert run("add", "t.csv", "--key", "id", "--keep-originals")[0] == 0
    raw = "v;id\r\nb;1\r\n"
    (work / "d.csv").write_bytes(raw.encode())
    assert run("upsert", "--file", "d.csv")[0] == 0
    orig = next((work / ".csvh/originals/t").glob("*.csv"))
    assert orig.read_bytes() == raw.encode()
    assert run("check")[0] == 0


def test_mixed_apply_covering_every_key_keeps_its_operations(repo, run):
    # every key of the result is in the change set, but the operations differ
    write(repo, "s.csv", "id;name;age\n1;a;10\n")
    run("snapshot", "--file", "s.csv")
    write(repo, "mix.csv", "id;name;_op\n1;z;update\n2;y;insert\n")
    assert run("apply", "--file", "mix.csv")[0] == 0
    [name] = [p.stem for p in (repo / ".csvh/deliveries/people").glob("*.json")
              if json.loads(p.read_text())["command"] == "apply"]
    out = run("delivery", "show", name)[1]
    assert out == "id;name;_op\n1;z;update\n2;y;insert\n"
    assert run("check")[0] == 0


def test_inbox_file_given_by_relative_path_is_moved(repo, run):
    inbox = repo / ".csvh/inbox"
    inbox.mkdir(exist_ok=True)
    (inbox / "drop.csv").write_text("id;age\n1;12\n")
    assert run("upsert", "--file", ".csvh/inbox/drop.csv")[0] == 0
    assert not (inbox / "drop.csv").exists() and (inbox / "applied/drop.csv").exists()


def test_inbox_subfolders(repo, run):
    sup = repo / ".csvh/inbox/supplier"
    sup.mkdir(parents=True)
    (sup / "drop.csv").write_text("id;age\n1;12\n")
    assert run("upsert", "--file", "supplier/drop.csv")[0] == 0      # looked up in the inbox
    applied = repo / ".csvh/inbox/applied/supplier"
    assert not (sup / "drop.csv").exists() and (applied / "drop.csv").exists()
    # the full path works too, and an applied file is never overwritten
    (sup / "drop.csv").write_text("id;age\n1;13\n")
    assert run("upsert", "--file", ".csvh/inbox/supplier/drop.csv")[0] == 0
    assert (applied / "drop.csv").read_text() == "id;age\n1;12\n"
    assert (applied / "drop-2.csv").read_text() == "id;age\n1;13\n"
    # a file in applied/ is delivered where it is, not moved again
    assert run("upsert", "--file", ".csvh/inbox/applied/supplier/drop.csv")[0] == 0
    assert (applied / "drop.csv").exists() and not (applied / "applied").exists()
    # lookups don't leave the inbox
    (repo / ".csvh/secret.csv").write_text("id;age\n1;1\n")
    code, _, err = run("upsert", "--file", "../secret.csv")
    assert code == 1 and "no such file" in err


def test_table_with_op_column_takes_row_commands(tmp_path, run, monkeypatch):
    d = tmp_path / "w"
    d.mkdir()
    git("init", "-q", "-b", "main", cwd=d)
    (d / "t.csv").write_text("id;_op;x\n1;a;p\n")
    monkeypatch.chdir(d)
    assert run("add", "t.csv", "--key", "id")[0] == 0
    write(d, "u.csv", "id;_op;x\n1;b;q\n2;c;r\n")
    code, _, err = run("upsert", "--file", "u.csv")
    assert code == 0, err
    assert git("show", "HEAD:t.csv", cwd=d).stdout == "_op;id;x\nb;1;q\nc;2;r\n"
    name = next((d / ".csvh/deliveries/t").glob("*.json")).stem
    assert run("delivery", "show", name)[1] == "_op;id;x\nb;1;q\nc;2;r\n"
    assert run("check")[0] == 0
    code, _, err = run("apply", "--file", "u.csv")
    assert code == 1 and "use insert, update, upsert or delete" in err
