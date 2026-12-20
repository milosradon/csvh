import os
import subprocess
from pathlib import Path

import pytest

from csvh.entry import main

SRC = str(Path(__file__).resolve().parents[1] / "src")


@pytest.fixture(autouse=True)
def isolated_git(monkeypatch, tmp_path):
    """Fixed identity, no user/system git config, csvh importable by `python -m csvh`."""
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    for who in ("AUTHOR", "COMMITTER"):
        monkeypatch.setenv(f"GIT_{who}_NAME", "tester")
        monkeypatch.setenv(f"GIT_{who}_EMAIL", "t@example.com")
    monkeypatch.setenv("PYTHONPATH", SRC + os.pathsep + os.environ.get("PYTHONPATH", ""))


def git(*args, cwd=None, check=True, input=None):
    p = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, input=input)
    if check and p.returncode != 0:
        raise AssertionError(f"git {' '.join(args)} failed:\n{p.stderr}")
    return p


@pytest.fixture
def run(capfd):
    """Run the csvh CLI in-process; returns (exit code, stdout, stderr).

    Captures at file-descriptor level, so output of subprocesses (csvh git) counts.
    """
    def _run(*args):
        capfd.readouterr()
        code = main(["--no-pager", *args])
        out, err = capfd.readouterr()
        return code, out, err
    return _run


def make_table(run, path, key, text, *options, date=None, name=None):
    """Create a table at ``path`` with the header of ``text`` and deliver ``text``
    as its first snapshot (``date``: its as-of date). Returns the snapshot's output."""
    header = text.splitlines()[0].split(";")
    args = ["create", str(path), "--key", key, "--columns", ",".join(header), *options]
    if name:
        args += ["--name", name]
    code, _, err = run(*args)
    assert code == 0, err
    src = Path(path).with_name(Path(path).name + ".first")
    src.write_text(text)
    args = ["snapshot", "-t", name or Path(path).stem, "--file", str(src)]
    if date:
        args += ["--date", date]
    code, out, err = run(*args)
    src.unlink()
    assert code == 0, err
    return out


@pytest.fixture
def repo(tmp_path, monkeypatch, run):
    """A git repo with table `people` (data/people.csv, key id): created, then
    filled by a snapshot delivery."""
    d = tmp_path / "work"
    (d / "data").mkdir(parents=True)
    git("init", "-q", "-b", "main", cwd=d)
    monkeypatch.chdir(d)
    make_table(run, "data/people.csv", "id", "id;name;age\n2;b;20\n1;a;10\n")
    return d
