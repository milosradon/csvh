"""Enforce the layered architecture (docs/plan.md, section 8).

- A layer subpackage may import only from layers below it (and from the
  package root ``csvh`` for ``CsvhError``).
- Another subpackage is imported only through its public ``__init__``,
  never through one of its internal modules.
"""

import ast
from pathlib import Path

PKG = Path(__file__).resolve().parents[1] / "src" / "csvh"

ROOT_NAMES = {"CsvhError", "__version__"}    # what the package root provides

# subpackage -> subpackages it may import
ALLOWED = {
    "csvio": set(),
    "algebra": {"csvio"},
    "gitx": set(),
    "store": {"csvio", "algebra", "gitx"},
    "domain": {"csvio", "algebra", "gitx", "store"},
    "workflows": {"csvio", "algebra", "gitx", "store", "domain"},
    "entry": {"csvio", "algebra", "gitx", "store", "domain", "workflows"},
}


def _imports(path: Path, layer: str):
    """Yield (lineno, absolute dotted module) for every csvh import in a module."""
    rel = path.relative_to(PKG).with_suffix("")
    parts = ["csvh", *rel.parts]
    if parts[-1] == "__init__":
        parts = parts[:-1]
        package = parts
    else:
        package = parts[:-1]
    tree = ast.parse(path.read_text(), str(path))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                if a.name.split(".")[0] == "csvh":
                    yield node.lineno, a.name
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                base = package[: len(package) - (node.level - 1)]
                mod = ".".join(base + ([node.module] if node.module else []))
            else:
                mod = node.module or ""
            if mod.split(".")[0] != "csvh":
                continue
            # "from csvh import algebra" / "from .. import csvio" name subpackages
            if mod == "csvh":
                for a in node.names:
                    yield node.lineno, f"csvh.{a.name}"
            else:
                yield node.lineno, mod


def _violations():
    out = []
    for layer, allowed in ALLOWED.items():
        d = PKG / layer
        if not d.is_dir():
            continue
        for path in sorted(d.rglob("*.py")):
            for lineno, mod in _imports(path, layer):
                parts = mod.split(".")
                where = f"{path.relative_to(PKG)}:{lineno}"
                if len(parts) == 1 or parts[1] in ROOT_NAMES:
                    continue                       # the package root
                target = parts[1]
                if target == layer:
                    continue                       # inside the own layer
                if target not in ALLOWED:
                    out.append(f"{where}: imports {mod}, which is not a layer")
                elif target not in allowed:
                    out.append(f"{where}: {layer} may not import {target}")
                elif len(parts) > 2:
                    out.append(f"{where}: import {target} through its package, not {mod}")
    return out


def test_layers_import_only_downward():
    assert _violations() == []


def test_checker_catches_violations(tmp_path, monkeypatch):
    fake = tmp_path / "csvh"
    for layer in ("csvio", "algebra"):
        (fake / layer).mkdir(parents=True)
        (fake / layer / "__init__.py").write_text("")
    (fake / "csvio" / "bad.py").write_text("from ..algebra import Schema\n")
    (fake / "algebra" / "bad.py").write_text("from ..csvio.dialect import read_csv\n"
                                             "from csvh import table\n")
    monkeypatch.setitem(globals(), "PKG", fake)
    v = _violations()
    assert any("csvio may not import algebra" in x for x in v)
    assert any("through its package" in x for x in v)
    assert any("not a layer" in x for x in v)
