"""Keep the agent plugin (plugin/) consistent with the CLI and with itself."""

import argparse
import json
import re
from pathlib import Path

from csvh import __version__
from csvh.entry.cli import INTERNAL, build_parser

ROOT = Path(__file__).resolve().parents[1]
PLUGIN = ROOT / "plugin"
SKILL = PLUGIN / "skills" / "csvh"


def _docs() -> str:
    return "\n".join(p.read_text() for p in sorted(SKILL.rglob("*.md")))


def _commands() -> list[str]:
    sub = next(a for a in build_parser()._actions
               if isinstance(a, argparse._SubParsersAction))
    return [name for name in sub.choices if name not in INTERNAL]


def test_every_command_is_documented():
    docs = _docs()
    missing = [c for c in _commands() if not re.search(rf"(`|csvh ){c}\b", docs)]
    assert not missing, f"commands not mentioned in plugin/skills/csvh: {missing}"


def test_manifests():
    plugin = json.loads((PLUGIN / ".claude-plugin" / "plugin.json").read_text())
    market = json.loads((ROOT / ".claude-plugin" / "marketplace.json").read_text())
    entry = next(p for p in market["plugins"] if p["name"] == plugin["name"])
    assert (ROOT / entry["source"]).resolve() == PLUGIN


def test_skill_frontmatter():
    text = (SKILL / "SKILL.md").read_text()
    m = re.match(r"---\n(.*?)\n---\n", text, re.S)
    assert m
    fields = dict(line.split(": ", 1) for line in m.group(1).splitlines())
    assert fields["name"] == "csvh"
    assert len(fields["description"]) <= 1024


def test_relative_links_resolve():
    for md in SKILL.rglob("*.md"):
        for target in re.findall(r"\]\(([^)#:]+)(?:#[^)]*)?\)", md.read_text()):
            assert (md.parent / target).exists(), f"{md.relative_to(ROOT)}: {target}"


def test_plugin_version_is_csvh_version():
    manifest = json.loads((PLUGIN / ".claude-plugin" / "plugin.json").read_text())
    assert manifest["version"] == __version__, \
        "plugin.json's version must equal csvh's __version__ (docs/plan.md, 13)"
