"""Merge-join of several key-sorted streams."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator
from typing import Any, TypeVar

from .errors import SchemaError

T = TypeVar("T")
_END = object()


def merge_join(key: Callable[[Any], Any], *streams: Iterable[Any],
               names: tuple[str, ...] | None = None) -> Iterator[tuple[Any, list[list[Any]]]]:
    """Walk sorted streams together.

    Yields ``(k, groups)`` for every key ``k`` in ascending order, where
    ``groups[i]`` lists the items of stream ``i`` with that key (empty if none).
    Raises SchemaError if a stream is not sorted by ``key``. Uniqueness is left
    to the caller (``len(group) > 1``).
    """
    names = names or tuple(f"stream {i}" for i in range(len(streams)))
    its = [iter(s) for s in streams]
    heads: list[Any] = [next(it, _END) for it in its]
    last: list[Any] = [_END] * len(its)

    while True:
        live = [key(h) for h in heads if h is not _END]
        if not live:
            return
        k = min(live)
        groups: list[list[Any]] = []
        for i, it in enumerate(its):
            g = []
            while heads[i] is not _END and key(heads[i]) == k:
                g.append(heads[i])
                heads[i] = next(it, _END)
            if heads[i] is not _END:
                hk = key(heads[i])
                if hk < k:
                    raise SchemaError(f"{names[i]} is not sorted by key")
            groups.append(g)
            if g:
                if last[i] is not _END and k < last[i]:
                    raise SchemaError(f"{names[i]} is not sorted by key")
                last[i] = k
        yield k, groups
