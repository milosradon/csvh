"""``file`` storage: the working csv is the tracked file; its blob is canonical."""

from __future__ import annotations

import io
from collections.abc import Iterable, Iterator
from pathlib import Path

from ..algebra import Row, Schema, SchemaError, rows_canonicalize, rows_check_order
from ..csvio import CsvFormatError, read_csv, read_csv_path, to_bytes, write_csv
from .. import gitx
from ..gitx import GitRepo, ObjectReader


def parse_canonical(schema: Schema, data: bytes, source: str) -> Iterator[Row]:
    """Rows of a blob that must already be canonical (header in canonical order, sorted)."""
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        raise CsvFormatError(f"{source}: not valid UTF-8") from None
    header, rows = read_csv(io.StringIO(text, newline=""), source)
    if header != schema.columns:
        raise SchemaError(f"{source} is not canonical: header {', '.join(header) or '(empty)'}"
                          f" instead of {', '.join(schema.columns)}"
                          " (was it committed without 'csvh install'? run 'csvh check')")
    return rows_check_order(schema, rows, source)


def canonical_bytes(schema: Schema, data: bytes, source: str) -> bytes:
    """Canonical form of arbitrary csv bytes for this table (the clean filter)."""
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise CsvFormatError(f"{source}: not valid UTF-8") from None
    header, rows = read_csv(io.StringIO(text, newline=""), source)
    return to_bytes(schema.columns, rows_canonicalize(schema, header, rows, what=source))


class FileStore:
    """One table stored as a single tracked csv file at ``path`` (relative to the root)."""

    def __init__(self, git: GitRepo, objects: ObjectReader, root: Path, path: str,
                 schema: Schema):
        self.git, self.objects = git, objects
        self.root, self.path, self.schema = root, path, schema

    @property
    def working_path(self) -> Path:
        return self.root / self.path

    def content_id(self, rev: str) -> str | None:
        """Blob id of the table at rev (equal ids <=> equal content)."""
        return self.objects.object_id(f"{rev}:{self.path}")

    def read_blob(self, blob_id: str, source: str | None = None) -> Iterator[Row]:
        data = self.objects.blob(blob_id)
        if data is None:
            raise SchemaError(f"missing object {blob_id}")
        return parse_canonical(self.schema, data, source or self.path)

    def read_rev(self, rev: str) -> Iterator[Row]:
        oid = self.content_id(rev)
        if oid is None:
            raise SchemaError(f"table file {self.path} does not exist at {rev}")
        return self.read_blob(oid, f"{rev}:{self.path}")

    def working_exists(self) -> bool:
        return self.working_path.is_file()

    def read_working(self) -> Iterator[Row]:
        """The working file in canonical order (sorted externally if large)."""
        with read_csv_path(self.working_path) as (header, rows):
            yield from rows_canonicalize(self.schema, header, rows, what=self.path)

    def write_working(self, rows: Iterable[Row]) -> None:
        """Replace the working file with canonical rows (atomically)."""
        tmp = self.working_path.with_name(self.working_path.name + ".csvh-tmp")
        try:
            with open(tmp, "w", encoding="utf-8", newline="") as f:
                write_csv(f, self.schema.columns, rows)
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise
        tmp.replace(self.working_path)

    def stage(self) -> list[str]:
        """Stage the working file (the clean filter canonicalizes it); returns staged paths."""
        gitx.git_add(self.git, self.path)
        return [self.path]
