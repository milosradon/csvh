"""L2 table storage: how one table is persisted. Only ``file`` storage so far."""

from .filetable import FileTable, canonical_bytes, parse_canonical

__all__ = ["FileTable", "canonical_bytes", "parse_canonical"]
