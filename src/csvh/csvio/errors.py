from .. import CsvhError


class CsvFormatError(CsvhError):
    """The input is not valid csv for csvh (encoding, field count, newlines, header)."""
