"""csvh backfill: dated snapshots from a manifest (docs/plan.md, section 5c)."""

import shutil

import pytest

from conftest import git, make_table


@pytest.fixture
def busy(tmp_path, monkeypatch, run):
    """Unrelated work committed now; table p (key id) created now and filled with the
    January extract by a backfill."""
    d = tmp_path / "busy"
    (d / "ex").mkdir(parents=True)
    git("init", "-q", "-b", "main", cwd=d)
    (d / "code.py").write_text("print(1)\n")
    git("add", "code.py", cwd=d)
    git("commit", "-q", "-m", "unrelated work", cwd=d)
    monkeypatch.chdir(d)
    extracts = {"01": "id;v\n1;a\n2;b\n", "02": "id;v\n1;A\n2;b\n3;c\n",
                "03": "id;v\n1;A\n3;C\n", "04": "id;v\n1;A\n3;C\n4;d\n"}
    for name, text in extracts.items():
        (d / "ex" / f"{name}.csv").write_text(text)
    code, _, err = run("create", "p.csv", "--key", "id", "--like", "ex/01.csv")
    assert code == 0, err
    code, _, err = run("backfill", "--manifest", manifest(d, "2024-01-31;ex/01.csv;"))
    assert code == 0, err
    return d


def manifest(repo, *lines, name="history.csv", header="date;file;label"):
    (repo / name).write_text("\n".join((header, *lines)) + "\n")
    return name


def head(repo):
    return git("rev-parse", "HEAD", cwd=repo).stdout.strip()


def table_states(repo):
    """(commit date, blob of p.csv) for every first-parent commit that touched the table,
    after its empty create."""
    out = git("log", "--first-parent", "--reverse", "--format=%cI %H", "--", "p.csv",
              ".csvh/deliveries", cwd=repo).stdout.split("\n")[1:-1]
    return [(d, git("rev-parse", f"{c}:p.csv", cwd=repo).stdout.strip())
            for d, c in (line.split() for line in out)]


def test_backfill_delivers_in_date_order_and_skips_what_is_applied(busy, run):
    m = manifest(busy, "2024-03-31;ex/03.csv;erp", "2024-02-29;ex/02.csv;erp")
    code, out, err = run("backfill", "--manifest", m)
    assert code == 0, err
    lines = out.splitlines()
    assert lines[0].startswith("2024-02-29T00:00:00Z  p  ex/02.csv  +1 -0 ~1  20240229T000000Z-")
    assert lines[1].startswith("2024-03-31T00:00:00Z  p  ex/03.csv  +0 -1 ~1  20240331T000000Z-")
    assert lines[-1] == "2 delivered, 0 already applied"
    assert [d[:10] for d, _ in table_states(busy)] == ["2024-01-31", "2024-02-29", "2024-03-31"]
    assert run("show", "--at", "2024-03-01")[1] == "id;v\n1;A\n2;b\n3;c\n"

    # a growing manifest: what is there is skipped, the new entry is delivered
    m = manifest(busy, "2024-03-31;ex/03.csv;erp", "2024-02-29;ex/02.csv;erp",
                 "2024-04-30;ex/04.csv;erp")
    code, out, err = run("backfill", "--manifest", m)
    assert code == 0, err
    assert "ex/02.csv  already applied (20240229T000000Z-" in out
    assert out.splitlines()[-1] == "1 delivered, 2 already applied"
    before = head(busy)
    assert run("backfill", "--manifest", m)[1].splitlines()[-1] == \
        "0 delivered, 3 already applied"
    assert head(busy) == before


def test_split_runs_give_the_same_history(busy, run, tmp_path, monkeypatch):
    m = manifest(busy, "2024-02-29;ex/02.csv", "2024-03-31;ex/03.csv", "2024-04-30;ex/04.csv",
                 header="date;file")
    assert run("backfill", "--manifest", m)[0] == 0
    once = table_states(busy)

    other = tmp_path / "other"
    git("clone", "-q", str(busy), str(other))
    git("reset", "-q", "--hard", "HEAD~3", cwd=other)
    shutil.copytree(busy / "ex", other / "ex")
    monkeypatch.chdir(other)
    assert run("install")[0] == 0
    m = manifest(other, "2024-03-31;ex/03.csv", "2024-02-29;ex/02.csv", header="date;file")
    assert run("backfill", "--manifest", m)[0] == 0
    m = manifest(other, "2024-04-30;ex/04.csv", "2024-03-31;ex/03.csv", "2024-02-29;ex/02.csv",
                 header="date;file")
    assert run("backfill", "--manifest", m)[0] == 0
    assert table_states(other) == once


def test_dry_run_writes_nothing(busy, run):
    before = head(busy)
    m = manifest(busy, "2024-02-29;ex/02.csv;erp")
    code, out, _ = run("backfill", "--manifest", m, "--dry")
    assert code == 0
    assert out.splitlines()[-1] == "1 to deliver, 0 already applied (dry run: nothing written)"
    assert head(busy) == before


@pytest.mark.parametrize("lines, header, message", [
    (["2024-01-15;ex/02.csv"], "date;file",
     "history.csv line 2: 2024-01-15T00:00:00Z lies before the last commit of table p"),
    (["2024-02-29;ex/02.csv", "2024-02-29;ex/03.csv"], "date;file",
     "history.csv lines 2 and 3: two entries for table p on 2024-02-29T00:00:00Z"),
    (["29.02.2024;ex/02.csv"], "date;file", "history.csv line 2: not an ISO 8601 date"),
    (["2024-02-29;ex/nope.csv"], "date;file", "history.csv line 2: cannot read ex/nope.csv"),
    (["2024-02-29;ex/02.csv;x"], "date;file;kind", "the 'kind' column is reserved"),
    (["2024-02-29;ex/02.csv;x"], "date;file;comment", "unknown column(s): comment"),
    (["ex/02.csv"], "file", "missing column(s): date"),
    (["2024-02-29;ex/02.csv;q"], "date;file;table", "history.csv line 2: no table named 'q'"),
    (["2999-01-01;ex/02.csv"], "date;file", "lies in the future"),
])
def test_errors_write_nothing(busy, run, lines, header, message):
    before = head(busy)
    code, _, err = run("backfill", "--manifest", manifest(busy, *lines, header=header))
    assert code == 1 and message in err, err
    assert head(busy) == before


def test_every_file_is_checked_before_the_first_commit(busy, run):
    (busy / "ex" / "bad.csv").write_text("id;w\n1;x\n")
    before = head(busy)
    m = manifest(busy, "2024-02-29;ex/02.csv", "2024-03-31;ex/bad.csv", header="date;file")
    code, _, err = run("backfill", "--manifest", m)
    assert code == 1 and "history.csv line 3: ex/bad.csv" in err, err
    assert head(busy) == before


def test_changed_content_for_an_applied_date_is_refused(busy, run):
    assert run("backfill", "--manifest", manifest(busy, "2024-02-29;ex/02.csv;erp"))[0] == 0
    code, _, err = run("backfill", "--manifest", manifest(busy, "2024-02-29;ex/03.csv;erp"))
    assert code == 1
    assert "table p already has a delivery for 2024-02-29T00:00:00Z" in err
    assert "with different content" in err


def test_tables_and_encodings_per_entry(busy, run):
    make_table(run, "q.csv", "k", "k;name\n1;x\n", date="2024-01-01")
    (busy / "ex" / "q2.csv").write_bytes("k;name\n1;Müller\n".encode("cp1252"))
    m = manifest(busy, "2024-02-29;ex/02.csv;p;", "2024-02-01;ex/q2.csv;q;cp1252",
                 header="date;file;table;encoding")
    code, out, err = run("backfill", "--manifest", m)
    assert code == 0, err
    assert [ln.split("  ")[1] for ln in out.splitlines()[:2]] == ["q", "p"]   # date order
    assert git("show", "HEAD~1:q.csv", cwd=busy).stdout == "k;name\n1;Müller\n"

    # without a table column, -t picks the table; there are two now
    m = manifest(busy, "2024-03-31;ex/03.csv", header="date;file")
    code, _, err = run("backfill", "--manifest", m)
    assert code == 1 and "history.csv line 2:" in err and "table" in err, err
    assert run("backfill", "-t", "p", "--manifest", m)[0] == 0
