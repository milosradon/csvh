"""L1 table algebra: pure, streaming operations on canonical tables.

Nothing here knows about git or files on disk. Tables are streams of rows
(tuples of str) in canonical order: columns sorted by name, rows sorted by key
(keyless tables by the whole row).
"""

from .changeset import (ApplyStats, ChangeRow, ChangeSet, OPS, apply_changeset,
                        read_changeset, read_snapshot)
from .delivery import (ALL_KEYS, LISTED_KEYS, SNAPSHOT, DeliveryRecord, KeyCollector,
                       Provenance, make_record, make_snapshot_record, rebuild_delivered,
                       record_name)
from .errors import ChangeSetError, SchemaError
from .join import merge_join
from .merge import (ADD_ADD, CELL, CONFLICT_COLUMNS, DELETE_MODIFY, OURS, THEIRS, Conflict,
                    Resolutions, apply_resolutions, conflict_table, merge3, read_resolutions)
from .rowdiff import (DELETE, INSERT, UPDATE, UPSERT, Hunk, RowChange, Summary,
                      diff_rows, effective_changeset, pair_hunks, summarize)
from .schema import Key, Row, Schema
from .sorting import DEFAULT_MAX_IN_MEMORY, canonicalize, check_order, sort_rows
from .versions import TIMELINE_COLUMNS, Step, Version, row_versions, timeline, trace

__all__ = [
    "ADD_ADD", "ALL_KEYS", "CELL", "CONFLICT_COLUMNS", "DEFAULT_MAX_IN_MEMORY", "DELETE",
    "DELETE_MODIFY", "INSERT", "LISTED_KEYS", "OPS", "SNAPSHOT", "TIMELINE_COLUMNS",
    "UPDATE", "UPSERT",
    "ApplyStats", "ChangeRow", "ChangeSet", "ChangeSetError", "Conflict", "DeliveryRecord",
    "Hunk", "Key", "KeyCollector", "Provenance", "Row", "RowChange", "Schema", "SchemaError",
    "Step", "Summary", "Version",
    "apply_changeset", "canonicalize", "check_order", "conflict_table", "diff_rows",
    "effective_changeset", "make_record", "make_snapshot_record", "merge3", "merge_join", "OURS", "THEIRS", "Resolutions", "apply_resolutions",
    "read_resolutions",
    "pair_hunks", "read_changeset", "read_snapshot", "rebuild_delivered", "record_name",
    "row_versions", "sort_rows", "summarize", "timeline", "trace",
]
