"""Create tests/fixtures/edition-1.tar.gz: a repository in edition 1 and the views of it.

Run once, by the release that introduced edition 1 (docs/plan.md, section 13),
and never again: later releases must read this archive and give the same
views. The archive holds ``repo/`` (a git repository with csvh's clone-local
config removed) and ``expected/<view>.out`` (the output of each view in
``VIEWS``, run from ``repo/``).

    PYTHONPATH=src python tests/fixtures/make_edition_1.py
"""

import os
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ARCHIVE = HERE / "edition-1.tar.gz"
EDITION = 1

# view name -> csvh arguments (after --no-pager); also used by tests/test_editions.py
VIEWS = {
    "show": ["show"],
    "show-first": ["show", "HEAD~3"],
    "log": ["log", "--changes", "--format", "json"],
    "diff": ["diff", "HEAD~3", "HEAD", "--format", "csv"],
    "timeline": ["timeline"],
    # recorded oldest first, before --order (0.5.3) made newest first the default
    "trace": ["trace", "--file", "keys.csv", "--format", "csv", "--order", "asc"],
    "delivery": ["delivery", "show", "{supplier-x}"],
    "compare": ["compare", "HEAD~1", "HEAD", "--format", "json"],
    "check": ["check"],
}


def view_args(repo: Path, name: str) -> list[str]:
    """The arguments of a view; ``{label}`` stands for the delivery with that label."""
    out = []
    for a in VIEWS[name]:
        if a.startswith("{") and a.endswith("}"):
            [rec] = (repo / ".csvh/deliveries/prices").glob(f"*-{a[1:-1]}.json")
            a = rec.stem
        out.append(a)
    return out


def csvh(*args, cwd, env, stdin=None):
    p = subprocess.run([sys.executable, "-m", "csvh", "--no-pager", *args], cwd=cwd, env=env,
                       capture_output=True, input=stdin)
    if p.returncode:
        raise SystemExit(f"csvh {' '.join(args)}: {p.stderr.decode()}")
    return p.stdout


def git(*args, cwd, env):
    subprocess.run(["git", *args], cwd=cwd, env=env, check=True, capture_output=True)


def main():
    from csvh.domain import EDITION as current
    if current != EDITION:
        raise SystemExit(f"this csvh writes edition {current}, not {EDITION}")
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        repo, expected = tmp / "repo", tmp / "expected"
        (repo / "data").mkdir(parents=True)
        expected.mkdir()
        env = {**os.environ, "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
               "HOME": str(tmp), "TZ": "UTC"}
        for who in ("AUTHOR", "COMMITTER"):
            env[f"GIT_{who}_NAME"] = "fixture"
            env[f"GIT_{who}_EMAIL"] = "fixture@example.com"

        def at(day):
            env["GIT_AUTHOR_DATE"] = env["GIT_COMMITTER_DATE"] = f"2026-03-{day:02d}T08:00:00Z"

        git("init", "-q", "-b", "main", cwd=repo, env=env)
        (repo / "data/prices.csv").write_text(
            "sku;name;price;currency\nB-200;Bolt M8;0.40;CHF\nA-100;Nut M8;0.15;CHF\n"
            "C-300;Washer M8;0.05;CHF\n")
        at(1)
        csvh("add", "data/prices.csv", "--key", "sku", "-m", "Track the price list",
             cwd=repo, env=env)
        at(2)
        csvh("upsert", "--file", "-", "--label", "supplier-x", "-m", "Supplier X, week 10",
             cwd=repo, env=env, stdin=b"sku;name;price;currency\nA-100;Nut M8;0.16;CHF\n"
                                       b"D-400;Lock washer M8;0.09;CHF\n")
        at(3)
        text = (repo / "data/prices.csv").read_text().replace("0.40", "0.42")
        (repo / "data/prices.csv").write_text(text)
        git("commit", "-qam", "Bolt price correction", cwd=repo, env=env)
        at(4)
        csvh("delete", "--file", "-", "--label", "catalog", "-m", "Discontinue washers",
             cwd=repo, env=env, stdin=b"sku\nC-300\n")

        (repo / "keys.csv").write_text("sku\nA-100\nC-300\n")
        for name in VIEWS:
            (expected / f"{name}.out").write_bytes(csvh(*view_args(repo, name), cwd=repo,
                                                        env=env))
        (repo / "keys.csv").unlink()

        # clone-local setup points at this machine's python; the test installs its own
        for section in ("filter.csvh", "diff.csvh", "merge.csvh", "merge.csvh-registry"):
            git("config", "--remove-section", section, cwd=repo, env=env)
        git("config", "--unset", "csvh.install", cwd=repo, env=env)
        for hook in ("pre-commit", "pre-push"):
            (repo / ".git/hooks" / hook).unlink()

        def clean(info):
            info.uid = info.gid = 0
            info.uname = info.gname = ""
            info.mtime = 0
            return info

        with tarfile.open(ARCHIVE, "w:gz") as tar:
            for top in ("repo", "expected"):
                tar.add(tmp / top, top, filter=clean)
    print(f"wrote {ARCHIVE}")


if __name__ == "__main__":
    main()
