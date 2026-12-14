"""Reading and writing csv in csvh's canonical dialect."""

from __future__ import annotations

import csv
import io
from collections import Counter
from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import IO

from .errors import CsvFormatError

Row = tuple[str, ...]

DELIMITER = ";"
_WRITE = dict(delimiter=DELIMITER, quotechar='"', quoting=csv.QUOTE_MINIMAL,
              lineterminator="\n")


def _check_cells(cells: list[str], source: str, lineno: int) -> None:
    for c in cells:
        if "\n" in c or "\r" in c:
            raise CsvFormatError(f"{source}:{lineno}: cell contains a newline: {c!r}")


def _check_header(header: list[str], source: str) -> None:
    _check_cells(header, source, 1)
    if any(h == "" for h in header):
        raise CsvFormatError(f"{source}:1: empty column name")
    dups = sorted(n for n, k in Counter(header).items() if k > 1)
    if dups:
        raise CsvFormatError(f"{source}:1: duplicate column name(s): {', '.join(dups)}")


def read_csv(stream: IO[str], source: str = "<csv>") -> tuple[Row, Iterator[Row]]:
    """Read header and a lazy row iterator from a text stream opened with newline=''.

    Validation errors are raised while iterating, with the line number.
    An empty input gives an empty header and no rows.
    """
    reader = csv.reader(stream, delimiter=DELIMITER, strict=True)
    try:
        first = next(reader)
    except StopIteration:
        return (), iter(())
    except csv.Error as e:
        raise CsvFormatError(f"{source}:1: {e}") from None
    except UnicodeDecodeError as e:
        raise CsvFormatError(f"{source}: not valid UTF-8: {e}") from None
    if first and first[0].startswith("﻿"):
        first[0] = first[0][1:]
    _check_header(first, source)
    header = tuple(first)

    def rows() -> Iterator[Row]:
        width = len(header)
        while True:
            try:
                cells = next(reader)
            except StopIteration:
                return
            except csv.Error as e:
                raise CsvFormatError(f"{source}:{reader.line_num}: {e}") from None
            except UnicodeDecodeError as e:
                raise CsvFormatError(f"{source}: not valid UTF-8: {e}") from None
            lineno = reader.line_num
            if not cells:
                continue
            if len(cells) != width:
                raise CsvFormatError(
                    f"{source}:{lineno}: {len(cells)} field(s), header has {width}")
            _check_cells(cells, source, lineno)
            yield tuple(cells)

    return header, rows()


def read_csv_bytes(data: bytes, source: str = "<csv>") -> tuple[Row, list[Row]]:
    """Read a whole csv from bytes (eagerly)."""
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as e:
        raise CsvFormatError(f"{source}: not valid UTF-8: {e}") from None
    header, rows = read_csv(io.StringIO(text, newline=""), source)
    return header, list(rows)


class read_csv_path:
    """Context manager: ``with read_csv_path(p) as (header, rows): ...`` (rows are lazy)."""

    def __init__(self, path: Path | str):
        self.path = Path(path)

    def __enter__(self) -> tuple[Row, Iterator[Row]]:
        try:
            self._f = open(self.path, encoding="utf-8-sig", newline="")
        except FileNotFoundError:
            raise CsvFormatError(f"file not found: {self.path}") from None
        return read_csv(self._f, str(self.path))

    def __exit__(self, *exc) -> None:
        self._f.close()


def write_csv(stream: IO[str], header: Iterable[str], rows: Iterable[Iterable[str]]) -> None:
    """Write header and rows in the canonical dialect to a text stream (newline='')."""
    w = csv.writer(stream, **_WRITE)
    header = list(header)
    if not header:
        return
    w.writerow(header)
    w.writerows(rows)


def to_bytes(header: Iterable[str], rows: Iterable[Iterable[str]]) -> bytes:
    buf = io.StringIO(newline="")
    write_csv(buf, header, rows)
    return buf.getvalue().encode("utf-8")


def format_line(row: Iterable[str]) -> str:
    """One row in the canonical dialect, without the line terminator."""
    buf = io.StringIO(newline="")
    csv.writer(buf, **_WRITE).writerow(list(row))
    return buf.getvalue()[:-1]


def parse_line(line: str, width: int | None = None, source: str = "<line>") -> Row:
    """Parse a single canonical line (as found in diff hunks) into a row."""
    try:
        rows = list(csv.reader([line], delimiter=DELIMITER, strict=True))
    except csv.Error as e:
        raise CsvFormatError(f"{source}: {e}: {line!r}") from None
    cells = rows[0] if rows else []
    if width is not None and len(cells) != width:
        raise CsvFormatError(f"{source}: {len(cells)} field(s), expected {width}: {line!r}")
    return tuple(cells)
