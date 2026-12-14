"""L2g git adapter: run git for one repository. No knowledge of tables.

Use it as a namespace: ``gitx.head(repo)``, ``gitx.log(repo, ...)``. ``GitRepo``
is immutable configuration and the functions are stateless; ``ObjectReader``
is the only stateful object (persistent ``git cat-file`` processes).
"""

from .errors import GitError
from .git import (ZERO, GitHunk, GitRepo, LogEntry, ObjectReader, add, added_paths,
                  adding_commit, commit_only, config_get, config_set, diff_hunks, git_path,
                  hash_object, head, is_ignored, is_tracked, is_unmerged, log, merge_file, mv,
                  operation_in_progress, out, parse_unified, passthrough, resolve, rev_before,
                  run, staged_blob_id, toplevel, tree_paths, var)

__all__ = ["ZERO", "GitError", "GitHunk", "GitRepo", "LogEntry", "ObjectReader", "add",
           "added_paths", "adding_commit", "commit_only", "config_get", "config_set",
           "diff_hunks", "git_path", "hash_object", "head", "is_ignored", "is_tracked",
           "is_unmerged", "log", "merge_file", "mv", "operation_in_progress", "out",
           "parse_unified", "passthrough", "resolve", "rev_before", "run", "staged_blob_id",
           "toplevel", "tree_paths", "var"]
