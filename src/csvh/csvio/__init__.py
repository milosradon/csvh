"""L0 csv i/o: the canonical csv dialect and per-row validation.

Every csv csvh reads or writes goes through here. Rules:
- UTF-8 (a leading BOM is accepted on input), ``;`` delimiter, ``"`` quoting
  only where needed, ``\\n`` line endings.
- A header row with unique, non-empty column names.
- Every row has exactly as many fields as the header. Blank lines are skipped.
- No cell, including the header, contains a newline (``\\n`` or ``\\r``), so one
  row is always one line.
"""

from .dialect import (
    format_line,
    parse_line,
    read_csv,
    read_csv_bytes,
    read_csv_path,
    to_bytes,
    write_csv,
)
from .errors import CsvFormatError

__all__ = [
    "CsvFormatError",
    "format_line",
    "parse_line",
    "read_csv",
    "read_csv_bytes",
    "read_csv_path",
    "to_bytes",
    "write_csv",
]
