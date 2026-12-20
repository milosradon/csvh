"""Delivery records: what is stored instead of a delivered file, and how to rebuild it.

A delivered change set equals the table state of its commit restricted to the
delivery's keys and columns (deleted keys carry only the key). The record
therefore keeps only the command, the columns, the operation(s) and, unless the
delivery covered every key of the resulting table, the list of keys. A snapshot
delivery *is* the resulting table, so its record keeps only provenance. A patch
delivery is its effective change set (its commit against its parent), so its
record keeps provenance and, for a delivery a rebuild turned into a patch, the
command it had (``was``; docs/plan.md, 5e).

Records carry no version of their own: they are in the edition of the commit
that holds them (docs/plan.md, section 13).
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from datetime import datetime, timezone

from .changeset import ApplyStats, ChangeSet
from .errors import SchemaError
from .join import rows_join
from .rowdiff import DELETE
from .schema import Key, Row, Schema

UTC_FORMAT = "%Y-%m-%dT%H:%M:%SZ"
SNAPSHOT = "snapshot"
PATCH = "patch"
ALL_KEYS = "all"
LISTED_KEYS = "listed"


@dataclass(frozen=True)
class Provenance:
    sha256: str            # of the original file bytes
    filename: str          # as given, or "stdin"
    delivered_at: str      # UTC, ISO 8601, e.g. 2026-12-12T15:30:00Z
    label: str = ""
    encoding: str = "utf-8"   # of the original bytes; the record leaves out utf-8
    as_of: str = ""           # UTC, the date the data is from (--date); "" if not given
    from_commit: str = ""     # snapshot --from: the commit whose table state was delivered

    @staticmethod
    def now() -> str:
        return datetime.now(timezone.utc).strftime(UTC_FORMAT)


@dataclass(frozen=True)
class DeliveryRecord:
    command: str                     # apply, insert, update, upsert, delete, snapshot, patch
    provenance: Provenance
    columns: tuple[str, ...] = ()    # change-set columns, canonical order
    op: str | None = None            # the single operation, None if mixed
    keys: str = ALL_KEYS             # ALL_KEYS or LISTED_KEYS (a keys file exists)
    had_op_column: bool = False
    was: str = ""                    # patch: the command it had before a rebuild made it one

    @property
    def is_snapshot(self) -> bool:
        return self.command == SNAPSHOT

    @property
    def is_patch(self) -> bool:
        return self.command == PATCH

    @property
    def name(self) -> str:
        return delivery_name(self.provenance)

    def to_json(self) -> dict:
        d: dict = {"command": self.command,
                   "provenance": {"sha256": self.provenance.sha256,
                                  "filename": self.provenance.filename,
                                  "delivered_at": self.provenance.delivered_at,
                                  "label": self.provenance.label}}
        if self.provenance.encoding != "utf-8":
            d["provenance"]["encoding"] = self.provenance.encoding
        if self.provenance.as_of:
            d["provenance"]["as_of"] = self.provenance.as_of
        if self.provenance.from_commit:
            d["provenance"]["from"] = self.provenance.from_commit
        if self.is_patch:
            if self.was:
                d["was"] = self.was
        elif not self.is_snapshot:
            d.update(columns=list(self.columns), op=self.op, keys=self.keys,
                     had_op_column=self.had_op_column)
        return d

    @classmethod
    def from_json(cls, d: dict) -> "DeliveryRecord":
        p = d["provenance"]
        prov = Provenance(p["sha256"], p["filename"], p["delivered_at"], p.get("label", ""),
                          p.get("encoding", "utf-8"), p.get("as_of", ""), p.get("from", ""))
        if d["command"] == SNAPSHOT:
            return cls(SNAPSHOT, prov)
        if d["command"] == PATCH:
            return cls(PATCH, prov, was=d.get("was", ""))
        return cls(d["command"], prov, tuple(d["columns"]), d.get("op"), d["keys"],
                   bool(d.get("had_op_column")))


def delivery_name(p: Provenance) -> str:
    """``<UTC timestamp>-<6 hex of sha256>-<label>``, e.g. 20261212T153000Z-3fa9c1-supplier.

    The timestamp is the as-of date if there is one, else the delivery time.
    """
    ts = (p.as_of or p.delivered_at).replace("-", "").replace(":", "")
    label = re.sub(r"[^A-Za-z0-9._-]+", "-", p.label or p.filename.rsplit("/", 1)[-1])
    label = label.strip("-.")[:40] or "delivery"
    if label.lower().endswith(".csv"):
        label = label[:-4] or "delivery"
    return f"{ts}-{p.sha256[:6]}-{label}"


def date_utc(value: str) -> datetime:
    """Parse an ISO 8601 date or date-time; without a zone it is UTC.

    ``2024-01-31``, ``2024-01-31T18:00``, ``2024-01-31T18:00:00+01:00``,
    ``2024-01-31T17:00:00Z``. Raises ValueError for anything else.
    """
    text = value.strip()
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        raise ValueError(f"not an ISO 8601 date: {value!r} (e.g. 2024-01-31 or "
                         f"2024-01-31T18:00:00+01:00)") from None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).replace(microsecond=0)


def date_format(dt: datetime) -> str:
    """A datetime as UTC ISO 8601, e.g. 2024-01-31T17:00:00Z."""
    return dt.astimezone(timezone.utc).strftime(UTC_FORMAT)


class KeyCollector:
    """``on_key`` sink for changeset_apply; keeps the delivered keys in key order."""

    def __init__(self) -> None:
        self.items: list[tuple[Key, str]] = []

    def __call__(self, key: Key, op: str) -> None:
        self.items.append((key, op))


def delivery_record(command: str, cs: ChangeSet, stats: ApplyStats, provenance: Provenance,
                keys: KeyCollector, op_column: str = "_op"
                ) -> tuple[DeliveryRecord, tuple[tuple[str, ...], list[Row]] | None]:
    """Record for a finished change-set delivery, plus the keys file (header, rows) if needed."""
    ops = stats.ops_seen or {cs.forced_op or "upsert"}
    op = next(iter(ops)) if len(ops) == 1 else None
    # with mixed operations the keys file keeps each row's operation, even when
    # the change set covers every key
    covers_all = (op is not None and stats.deletes == 0
                  and stats.changeset_rows == stats.result_rows)
    rec = DeliveryRecord(command, provenance, cs.columns, op,
                         ALL_KEYS if covers_all else LISTED_KEYS, cs.had_op_column)
    if covers_all:
        return rec, None
    header = cs.schema.key + ((op_column,) if op is None else ())
    rows = [k + ((o,) if op is None else ()) for k, o in keys.items]
    return rec, (header, rows)


def delivery_snapshot_record(provenance: Provenance) -> DeliveryRecord:
    return DeliveryRecord(SNAPSHOT, provenance)


def delivery_as_patch(record: DeliveryRecord) -> DeliveryRecord:
    """The record of a delivery replayed as a patch: same provenance, the old command in was."""
    if record.is_patch:
        return record
    return DeliveryRecord(PATCH, record.provenance, was=record.command)


def delivery_rebuild(schema: Schema, record: DeliveryRecord, result: Iterable[Row],
                      keys_file: tuple[tuple[str, ...], Iterable[Row]] | None = None,
                      op_column: str = "_op") -> tuple[tuple[str, ...], Iterator[Row]]:
    """Rebuild the delivered change set (or snapshot) from the commit's table state.

    The non-key values of delete rows are not kept, so they come back empty.
    A patch is the diff of its commit against its parent, so it isn't rebuilt here.
    """
    if record.is_patch:
        raise SchemaError(f"delivery {record.name} is a patch: its change set needs the "
                          f"parent state")
    if record.is_snapshot:
        return schema.columns, iter(result)

    col_idx = tuple(schema.index(c) for c in record.columns)
    with_op = record.had_op_column
    header = record.columns + ((op_column,) if with_op else ())

    def out(row_values: Row, op: str) -> Row:
        return row_values + ((op,) if with_op else ())

    def project(row: Row) -> Row:
        return tuple(row[i] for i in col_idx)

    def key_only(key: Key) -> Row:
        cells = [""] * len(record.columns)
        for kc, v in zip(schema.key, key):
            cells[record.columns.index(kc)] = v
        return tuple(cells)

    if record.keys == ALL_KEYS:
        return header, (out(project(r), record.op or "upsert") for r in result)

    if keys_file is None:
        raise SchemaError(f"delivery {record.name}: keys file missing")
    k_header, k_rows = keys_file
    if k_header[:len(schema.key)] != schema.key:
        raise SchemaError(f"delivery {record.name}: keys file has wrong columns")
    nk = len(schema.key)

    def rows() -> Iterator[Row]:
        for k, (krows, trows) in rows_join(
                lambda x: x[0], ((r[:nk], r) for r in k_rows),
                ((schema.key_of(r), r) for r in result), names=("keys file", "table")):
            if not krows:
                continue
            kr = krows[0][1]
            op = kr[nk] if record.op is None else record.op
            if op == DELETE:
                if trows:
                    raise SchemaError(f"delivery {record.name}: deleted key "
                                      f"({schema.key_desc(k)}) is still in the table")
                yield out(key_only(k), op)
            else:
                if not trows:
                    raise SchemaError(f"delivery {record.name}: key ({schema.key_desc(k)}) "
                                      "is missing from the table")
                yield out(project(trows[0][1]), op)

    return header, rows()
