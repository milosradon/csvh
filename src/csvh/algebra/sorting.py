"""External sort, canonicalization and order checks for row streams."""

from __future__ import annotations

import csv
import heapq
import tempfile
from collections.abc import Callable, Iterable, Iterator
from itertools import islice
from pathlib import Path

from .errors import SchemaError
from .schema import Row, Schema

DEFAULT_MAX_IN_MEMORY = 500_000  # rows held in memory per sorted run


def rows_sort(rows: Iterable[Row], key: Callable[[Row], object],
              max_in_memory: int = DEFAULT_MAX_IN_MEMORY) -> Iterator[Row]:
    """Sort rows of strings; spills sorted runs to temp files above max_in_memory.

    The sort is stable. Temp files are removed when the iterator is exhausted
    or closed.
    """
    it = iter(rows)
    first = list(islice(it, max_in_memory))
    first.sort(key=key)
    nxt = list(islice(it, 1))
    if not nxt:  # everything fit in memory
        yield from first
        return

    with tempfile.TemporaryDirectory(prefix="csvh-sort-") as tmp:
        runs: list[Path] = []

        def spill(chunk: list[Row]) -> None:
            p = Path(tmp) / f"run{len(runs)}.csv"
            with open(p, "w", encoding="utf-8", newline="") as f:
                csv.writer(f, lineterminator="\n").writerows(chunk)
            runs.append(p)

        spill(first)
        del first
        chunk = nxt + list(islice(it, max_in_memory - 1))
        while chunk:
            chunk.sort(key=key)
            spill(chunk)
            chunk = list(islice(it, max_in_memory))
        files = [open(p, encoding="utf-8", newline="") for p in runs]
        try:
            def run(i: int, f) -> Iterator[tuple]:
                # (key, run index, position) keeps the merge stable across runs
                for pos, r in enumerate(csv.reader(f)):
                    yield key(r), i, pos, tuple(r)

            for *_, row in heapq.merge(*(run(i, f) for i, f in enumerate(files))):
                yield row
        finally:
            for f in files:
                f.close()


def rows_check_order(schema: Schema, rows: Iterable[Row], what: str = "table") -> Iterator[Row]:
    """Pass rows through, raising SchemaError if they aren't in canonical order.

    For keyed tables keys must be strictly increasing (which also means unique).
    """
    prev = None
    for row in rows:
        k = schema.sort_key(row)
        if prev is not None:
            if schema.keyed and k == prev:
                raise SchemaError(f"duplicate key in {what}: ({schema.key_desc(k)})")
            if k < prev:
                raise SchemaError(f"{what} is not in canonical order at ({_desc(schema, k)})")
        prev = k
        yield row


def _desc(schema: Schema, k) -> str:
    return schema.key_desc(k) if schema.keyed else ", ".join(k)


def rows_canonicalize(schema: Schema, header: tuple[str, ...], rows: Iterable[Row],
                 max_in_memory: int = DEFAULT_MAX_IN_MEMORY,
                 what: str = "table") -> Iterator[Row]:
    """Reorder columns into schema order, sort rows canonically, check key uniqueness.

    ``header`` must have exactly the schema's column set.
    """
    proj = schema.project_from(header)
    identity = proj == tuple(range(len(proj)))
    projected = rows if identity else (tuple(r[i] for i in proj) for r in rows)
    return rows_check_order(schema, rows_sort(projected, schema.sort_key, max_in_memory), what)
