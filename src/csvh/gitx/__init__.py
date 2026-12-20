"""L2g git adapter: run git for one repository. No knowledge of tables.

Use it as a namespace: ``gitx.rev_head(repo)``, ``gitx.git_log(repo, ...)``. ``GitRepo``
is immutable configuration and the functions are stateless; ``ObjectReader``
is the only stateful object (persistent ``git cat-file`` processes).
"""

from .errors import GitError
from .git import (ZERO, CommitInfo, GitHunk, GitRepo, Ident, LogEntry, ObjectReader,
                  diff_hunks, diff_parse_unified, git_add, git_commit_only, git_config_get,
                  git_config_set, git_log, git_merge_file, git_mv, git_var, hist_added_paths,
                  hist_adding_commit, hist_changed_paths, hist_last_touching, index_blob_id,
                  index_has, index_is_unmerged, obj_blob_id, obj_blob_write, obj_commit_read,
                  obj_commit_write, obj_ident, obj_tree_edit, repo_busy, repo_clone_local,
                  repo_git_dir, repo_ignores, repo_path, repo_toplevel, rev_branch,
                  rev_date_epoch, rev_first_parents, rev_head, rev_is_ancestor, rev_is_commit,
                  rev_merge_base, rev_resolve, rev_set_branch, rev_set_ref, run, run_attached,
                  run_text, tree_paths)

__all__ = ["ZERO", "CommitInfo", "GitError", "GitHunk", "GitRepo", "Ident", "LogEntry",
           "ObjectReader", "diff_hunks", "diff_parse_unified", "git_add", "git_commit_only",
           "git_config_get", "git_config_set", "git_log", "git_merge_file", "git_mv", "git_var",
           "hist_added_paths", "hist_adding_commit", "hist_changed_paths", "hist_last_touching",
           "index_blob_id", "index_has", "index_is_unmerged", "obj_blob_id", "obj_blob_write",
           "obj_commit_read", "obj_commit_write", "obj_ident", "obj_tree_edit", "repo_busy",
           "repo_clone_local", "repo_git_dir", "repo_ignores", "repo_path", "repo_toplevel",
           "rev_branch", "rev_date_epoch", "rev_first_parents", "rev_head", "rev_is_ancestor",
           "rev_is_commit", "rev_merge_base", "rev_resolve", "rev_set_branch", "rev_set_ref", "run",
           "run_attached", "run_text", "tree_paths"]
