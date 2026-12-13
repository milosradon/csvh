"""L2 table storage: how one table is persisted. Only ``file`` storage so far."""

from .filestore import FileStore, canonical_bytes, parse_canonical

__all__ = ["FileStore", "canonical_bytes", "parse_canonical"]
