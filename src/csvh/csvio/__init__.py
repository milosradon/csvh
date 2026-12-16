"""L0 csv i/o: the canonical csv dialect and per-row validation.

Every csv csvh reads or writes goes through here. Rules:
- UTF-8 (a leading BOM is accepted on input; incoming files may be decoded
  from another encoding, see ``encoding``), ``;`` delimiter, ``"`` quoting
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
    read_header,
    to_bytes,
    write_csv,
)
from .encoding import UTF8, decode, normalize_encoding, transcode
from .errors import CsvFormatError

__all__ = [
    "CsvFormatError",
    "UTF8",
    "decode",
    "format_line",
    "normalize_encoding",
    "parse_line",
    "read_csv",
    "read_csv_bytes",
    "read_csv_path",
    "read_header",
    "to_bytes",
    "transcode",
    "write_csv",
]
