"""L1 table algebra: pure, streaming operations on canonical tables.

Nothing here knows about git or files on disk. Tables are streams of rows
(tuples of str) in canonical order: columns sorted by name, rows sorted by key
(keyless tables by the whole row).
"""

from .changeset import (OPS, ApplyStats, ChangeRow, ChangeSet, changeset_apply, changeset_read,
                        snapshot_read)
from .delivery import (ALL_KEYS, LISTED_KEYS, PATCH, SNAPSHOT, DeliveryRecord, KeyCollector,
                       Provenance, date_format, date_utc, delivery_as_patch, delivery_name,
                       delivery_rebuild, delivery_record, delivery_snapshot_record)
from .errors import ChangeSetError, ReplayError, SchemaError
from .history import (TIMELINE_COLUMNS, Step, Version, history_timeline, history_trace,
                      history_versions)
from .join import rows_join
from .overrides import (CELL_OVERRIDE, DELETE_OVERRIDE, OVERRIDE_COLUMNS, RESTORE_OVERRIDE,
                        Override, OverrideCount, rows_overrides)
from .plan import (ACTIONS, COMMIT_SOURCE, DELIVERY_SOURCE, DROP, KEEP, NEW_ENTRY,
                   PATCH_ACTION, PLAN_COLUMNS, SNAPSHOT_ACTION, PlanEntry, plan_commit,
                   plan_delivery, plan_keep)
from .merge import (ADD_ADD, CELL, CONFLICT_COLUMNS, DELETE_MODIFY, OURS, THEIRS, Conflict,
                    Resolutions, rows_merge, rows_merge_apply_resolutions,
                    rows_merge_conflict_table, rows_merge_read_resolutions)
from .replay import DeliveryReplay, replay_edit
from .rowdiff import (DELETE, INSERT, UPDATE, UPSERT, Hunk, RowChange, Summary, rows_diff,
                      rows_diff_pair_hunks, rows_diff_summarize, rows_diff_to_changeset)
from .schema import Key, Row, Schema
from .sorting import DEFAULT_MAX_IN_MEMORY, rows_canonicalize, rows_check_order, rows_sort

__all__ = [
    "ADD_ADD", "ALL_KEYS", "CELL", "CONFLICT_COLUMNS", "DEFAULT_MAX_IN_MEMORY", "DELETE",
    "DELETE_MODIFY", "INSERT", "LISTED_KEYS", "OPS", "OURS", "SNAPSHOT", "THEIRS",
    "TIMELINE_COLUMNS", "UPDATE", "UPSERT", "COMMIT_SOURCE", "DELIVERY_SOURCE", "PLAN_COLUMNS",
    "ACTIONS", "DROP", "KEEP", "NEW_ENTRY", "PATCH_ACTION", "SNAPSHOT_ACTION",
    "CELL_OVERRIDE", "DELETE_OVERRIDE", "OVERRIDE_COLUMNS", "RESTORE_OVERRIDE", "Override",
    "OverrideCount", "rows_overrides",
    "PlanEntry", "plan_commit", "plan_delivery", "plan_keep", "DeliveryReplay", "ReplayError", "replay_edit",
    "ApplyStats", "ChangeRow", "ChangeSet", "ChangeSetError", "Conflict", "DeliveryRecord",
    "Hunk", "Key", "KeyCollector", "Provenance", "Resolutions", "Row", "RowChange", "Schema",
    "SchemaError", "Step", "Summary", "Version",
    "changeset_apply", "changeset_read", "date_format", "date_utc",
    "delivery_name", "delivery_rebuild", "delivery_as_patch", "PATCH", "delivery_record", "delivery_snapshot_record",
    "history_timeline", "history_trace", "history_versions",
    "rows_canonicalize", "rows_check_order", "rows_join", "rows_sort",
    "rows_diff", "rows_diff_pair_hunks", "rows_diff_summarize", "rows_diff_to_changeset",
    "rows_merge", "rows_merge_apply_resolutions", "rows_merge_conflict_table",
    "rows_merge_read_resolutions",
    "snapshot_read",
]
