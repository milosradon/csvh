"""Editions and install levels (docs/plan.md, section 13)."""

import json
import os
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest

from csvh.domain import (EDITION, INSTALL_LEVEL, DomainError, EditionError, Registry,
                         TableSpec, editions, merge_registries)
from conftest import git, make_table

FIXTURES = Path(__file__).resolve().parent / "fixtures"
sys.path.insert(0, str(FIXTURES))
import make_edition_1  # noqa: E402


def set_edition(repo, edition):
    p = repo / ".csvh/tables.json"
    reg = json.loads(p.read_text())
    reg["edition"] = edition
    p.write_text(json.dumps(reg))


def csvh_proc(*args, cwd, input=b""):
    return subprocess.run([sys.executable, "-m", "csvh", *args], cwd=cwd, input=input,
                          capture_output=True, env=os.environ)


# ---- what csvh writes ---------------------------------------------------------------

def test_version_names_the_editions(tmp_path):
    out = csvh_proc("--version", cwd=tmp_path).stdout.decode()
    assert f"(edition {EDITION}, reads 1" in out


def test_new_repository_is_current_edition(repo, run):
    reg = json.loads((repo / ".csvh/tables.json").read_text())
    assert reg["edition"] == EDITION and "format" not in reg
    attrs = (repo / ".gitattributes").read_text()
    assert "/.csvh/tables.json merge=csvh-registry" in attrs
    assert "/.gitattributes merge=union" in attrs
    assert git("config", "csvh.install", cwd=repo).stdout.strip() == str(INSTALL_LEVEL)
    assert git("config", "merge.csvh-registry.driver", cwd=repo).stdout.strip()
    assert f"level {INSTALL_LEVEL}" in (repo / ".git/hooks/pre-commit").read_text()
    assert f"edition {EDITION}" in run("status")[1]
    code, out, _ = run("tables", "--format", "json")
    assert code == 0 and json.loads(out)["edition"] == EDITION
    assert "people" in json.loads(out)["tables"]


def test_delivery_record_has_no_version_of_its_own(repo, run):
    (repo / "d.csv").write_text("id;age\n1;11\n")
    code, _, err = run("update", "--file", str(repo / "d.csv"))
    assert code == 0, err
    recs = list((repo / ".csvh/deliveries/people").glob("*.json"))
    assert len(recs) == 2 and not any("format" in json.loads(r.read_text()) for r in recs)


# ---- a repository of a newer edition ------------------------------------------------

@pytest.fixture
def newer(repo):
    set_edition(repo, EDITION + 1)
    git("commit", "-q", "--no-verify", "-am", "from the future", cwd=repo)
    return repo


@pytest.mark.parametrize("args", [
    ("status",), ("show",), ("log",), ("tables",), ("check",),
    ("update", "--file", "d.csv"), ("rm",), ("resolve",),
])
def test_newer_edition_is_refused(newer, run, args):
    (newer / "d.csv").write_text("id;age\n1;11\n")
    code, _, err = run(*args)
    assert code == 5, err
    assert f"edition {EDITION + 1}" in err and "upgrade csvh" in err


def test_newer_edition_in_git_drivers_and_hooks(newer):
    data = b"id;name;age\n2;b;20\n1;a;10\n"
    p = csvh_proc("filter-clean", "data/people.csv", cwd=newer, input=data)
    assert p.returncode == 0 and p.stdout == data           # staged unchanged
    assert b"upgrade csvh" in p.stderr
    p = subprocess.run([str(newer / ".git/hooks/pre-commit")], cwd=newer, capture_output=True)
    assert p.returncode == 5 and b"upgrade csvh" in p.stderr
    f = newer / "f.csv"
    f.write_bytes(data)
    p = csvh_proc("merge-driver", str(f), str(f), str(f), "data/people.csv", cwd=newer)
    assert p.returncode != 0 and b"upgrade csvh" in p.stderr


def test_missing_or_invalid_edition(repo, run):
    for bad in (None, "1", 0):
        set_edition(repo, bad)
        code, _, err = run("status")
        assert code == 5 and "no valid edition" in err


def test_editions_read_and_written(monkeypatch):
    """With edition 3 current: 2 and 3 are written, 1 only read, 4 refused."""
    monkeypatch.setattr(editions, "EDITION", 3)
    monkeypatch.setattr(editions, "READS", range(1, 4))
    monkeypatch.setattr(editions, "WRITES", range(2, 4))
    editions.require_writable(2, "x")
    with pytest.raises(EditionError, match="run 'csvh upgrade'"):
        editions.require_writable(1, "x")
    assert editions.require_readable(1, "x") == 1
    with pytest.raises(EditionError, match="upgrade csvh"):
        editions.require_readable(4, "x")
    assert editions.describe() == "edition 3, reads 1-3"


# ---- install level -------------------------------------------------------------------

def test_outdated_and_newer_install_level(repo, run):
    git("config", "--unset", "csvh.install", cwd=repo)
    assert "drivers outdated" in run("status")[2]
    assert run("install")[0] == 0
    assert "outdated" not in run("status")[2]
    git("config", "csvh.install", str(INSTALL_LEVEL + 1), cwd=repo)
    for args in (("status",), ("install",)):
        code, _, err = run(*args)
        assert code == 5 and "set up by a newer csvh" in err
    assert git("config", "csvh.install", cwd=repo).stdout.strip() == str(INSTALL_LEVEL + 1)


# ---- merging tables.json -------------------------------------------------------------

def spec(name, path):
    return TableSpec(name, path, ("id",), ("id", "x"))


def reg(*specs, edition=EDITION):
    return Registry({s.name: s for s in specs}, edition)


def test_merge_registries():
    a, b, c = spec("a", "a.csv"), spec("b", "b.csv"), spec("c", "c.csv")
    merged, conflicts = merge_registries(reg(a), reg(a, b), reg(c))   # theirs removed a
    assert sorted(merged.tables) == ["b", "c"] and not conflicts
    moved1, moved2 = spec("a", "x.csv"), spec("a", "y.csv")
    _, conflicts = merge_registries(reg(a), reg(moved1), reg(moved2))
    assert conflicts and "table a" in conflicts[0]
    _, conflicts = merge_registries(reg(), reg(spec("p", "s.csv")), reg(spec("q", "s.csv")))
    assert conflicts and "both use s.csv" in conflicts[0]
    with pytest.raises(DomainError, match="cannot merge across editions"):
        merge_registries(reg(a), reg(a), reg(a, edition=EDITION + 1))


def test_registry_merge_driver(tmp_path, monkeypatch, run):
    a, b, c = spec("a", "a.csv"), spec("b", "b.csv"), spec("c", "c.csv")
    files = {}
    for side, r in (("base", reg(a)), ("ours", reg(a, b)), ("theirs", reg(a, c))):
        files[side] = tmp_path / side
        files[side].write_bytes(r.to_bytes())
    git("init", "-q", cwd=tmp_path)
    monkeypatch.chdir(tmp_path)
    paths = [str(files[s]) for s in ("base", "ours", "theirs")]
    code, _, err = run("merge-registry", *paths, ".csvh/tables.json")
    assert code == 0, err
    assert sorted(Registry.from_bytes(files["ours"].read_bytes()).tables) == ["a", "b", "c"]
    files["theirs"].write_bytes(reg(a, edition=EDITION + 1).to_bytes())
    code, _, err = run("merge-registry", *paths, ".csvh/tables.json")
    assert code == 1 and "upgrade csvh" in err


def test_branches_adding_tables_merge_cleanly(repo, run):
    git("checkout", "-qb", "feature", cwd=repo)
    make_table(run, "b.csv", "id", "id;x\n1;b\n")
    git("checkout", "-q", "main", cwd=repo)
    make_table(run, "c.csv", "id", "id;x\n1;c\n")
    code, _, err = run("merge", "feature")      # feature has deliveries (docs/plan.md, 5d)
    assert code == 0, err
    code, out, _ = run("tables", "--format", "json")
    assert sorted(json.loads(out)["tables"]) == ["b", "c", "people"]
    assert run("check")[1] == "ok\n"


# ---- frozen repositories of earlier editions ----------------------------------------

@pytest.mark.parametrize("edition", [1])
def test_frozen_edition_still_reads_the_same(tmp_path, monkeypatch, run, edition):
    with tarfile.open(FIXTURES / f"edition-{edition}.tar.gz") as tar:
        tar.extractall(tmp_path, filter="data")
    repo = tmp_path / "repo"
    monkeypatch.chdir(repo)
    assert run("install")[0] == 0
    (repo / "keys.csv").write_text("sku\nA-100\nC-300\n")
    for name in make_edition_1.VIEWS:
        code, out, err = run(*make_edition_1.view_args(repo, name))
        assert code == 0, f"{name}: {err}"
        expected = (tmp_path / "expected" / f"{name}.out").read_text()
        if "json" in make_edition_1.VIEWS[name]:
            # json may gain keys; every key it had keeps its value (docs/plan.md, 13)
            assert_contains(json.loads(out), json.loads(expected), name)
        else:
            assert out == expected, name


def assert_contains(got, expected, where):
    """``got`` has everything ``expected`` has: equal scalars, same-length lists,
    and dicts with at least ``expected``'s keys."""
    if isinstance(expected, dict):
        assert isinstance(got, dict), where
        for k, v in expected.items():
            assert k in got, f"{where}: {k} is missing"
            assert_contains(got[k], v, f"{where}.{k}")
    elif isinstance(expected, list):
        assert isinstance(got, list) and len(got) == len(expected), where
        for i, (g, e) in enumerate(zip(got, expected)):
            assert_contains(g, e, f"{where}[{i}]")
    else:
        assert got == expected, f"{where}: {got!r} != {expected!r}"
