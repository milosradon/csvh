"""Editions: which on-disk contract a repository uses, and which ones this csvh handles.

The edition covers everything csvh writes into history: canonical form,
``tables.json``, the ``.csvh/`` layout, delivery records and conflict files
(docs/plan.md, section 13). It is stored in ``tables.json``, so every commit
states its own edition.

The install level versions what ``csvh install`` writes into a clone's
``.git/config`` and hooks, which history doesn't carry.
"""

from __future__ import annotations

from .errors import EditionError

EDITION = 1                        # created by ``add``, and the target of ``upgrade``
READS = range(1, EDITION + 1)      # editions whose commits csvh can read
WRITES = range(max(1, EDITION - 1), EDITION + 1)   # this one and the previous one
INSTALL_LEVEL = 2                  # bump when driver command lines or hooks change


def _span(r: range) -> str:
    return str(r.start) if len(r) == 1 else f"{r.start}-{r.stop - 1}"


def describe() -> str:
    """For ``csvh --version``: ``edition 1, reads 1``."""
    return f"edition {EDITION}, reads {_span(READS)}"


def require_readable(edition: object, source: str) -> int:
    if not isinstance(edition, int) or isinstance(edition, bool) or edition < 1:
        raise EditionError(f"{source}: no valid edition ({edition!r})")
    if edition > READS.stop - 1:
        raise EditionError(f"{source} is edition {edition}; this csvh reads up to edition "
                           f"{READS.stop - 1}: upgrade csvh")
    if edition < READS.start:
        raise EditionError(f"{source} is edition {edition}, which this csvh no longer reads "
                           f"(it reads {_span(READS)})")
    return edition


def require_writable(edition: int, source: str) -> None:
    require_readable(edition, source)
    if edition not in WRITES:
        raise EditionError(f"{source} is edition {edition}; this csvh writes editions "
                           f"{_span(WRITES)}: run 'csvh upgrade'")


def require_install_level(level: int | None) -> None:
    """A clone set up by a newer csvh is an error (its drivers may not match this one)."""
    if level is not None and level > INSTALL_LEVEL:
        raise EditionError(f"this clone was set up by a newer csvh (install level {level}; "
                           f"this csvh knows up to {INSTALL_LEVEL}): upgrade csvh")
