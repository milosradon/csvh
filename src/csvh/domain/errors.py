from .. import CsvhError


class DomainError(CsvhError):
    """Wrong use of tables or the repository (unknown table, bad path, ...)."""


class ConstantViolation(CsvhError):
    """An attempt to change a fixed property: key, column set, storage mode."""


class EditionError(CsvhError):
    """The repository or clone needs a different csvh (docs/plan.md, section 13)."""
