from .. import CsvhError


class DomainError(CsvhError):
    """Wrong use of tables or the repository (unknown table, bad path, ...)."""


class ConstantViolation(CsvhError):
    """An attempt to change a fixed property: key, column set, storage mode."""
