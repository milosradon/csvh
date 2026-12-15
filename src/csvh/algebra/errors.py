from .. import CsvhError


class SchemaError(CsvhError):
    """Data doesn't fit the table's schema: columns, key, duplicates, order."""


class ChangeSetError(CsvhError):
    """A change set is invalid or can't be applied (e.g. insert of an existing key)."""
