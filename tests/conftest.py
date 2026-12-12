import os
import subprocess

import pytest

from csvh.cli import main


@pytest.fixture(autouse=True)
def git_identity(monkeypatch, tmp_path):
    for var in ("NAME", "EMAIL"):
        monkeypatch.setenv(f"GIT_AUTHOR_{var}", "tester" if var == "NAME" else "t@example.com")
        monkeypatch.setenv(f"GIT_COMMITTER_{var}", "tester" if var == "NAME" else "t@example.com")
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("HOME", str(tmp_path / "home"))


@pytest.fixture
def run(capsys):
    """Run the csvh CLI in-process; returns (exit code, stdout, stderr)."""
    def _run(*args):
        code = main(list(args))
        out, err = capsys.readouterr()
        return code, out, err
    return _run


@pytest.fixture
def repo_dir(tmp_path, monkeypatch, run):
    d = tmp_path / "work"
    d.mkdir()
    (d / "t.csv").write_text("id,name\n1,a\n2,b\n")
    monkeypatch.chdir(d)
    code, out, err = run("init", "t.csv", "--key", "id")
    assert code == 0, err
    return d


def git(*args, cwd):
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True).stdout
