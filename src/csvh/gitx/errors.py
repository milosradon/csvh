from .. import CsvhError


class GitError(CsvhError):
    """A git command failed; the message carries git's stderr."""
