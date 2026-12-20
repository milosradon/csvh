"""Finding the pager, choosing table columns (entry/output.py)."""

from csvh.entry.output import resolve_pager, table_columns


def test_pager_on_path_is_used_as_given():
    assert resolve_pager("less -R", which=lambda p: f"/usr/bin/{p}", windows=False) == "less -R"


def test_missing_pager_means_no_pager():
    assert resolve_pager("less", which=lambda p: None, windows=False) is None
    assert resolve_pager("less", which=lambda p: None, windows=True) is None


def test_git_for_windows_less_is_found_next_to_git(tmp_path):
    git_root = tmp_path / "Program Files" / "Git"
    (git_root / "cmd").mkdir(parents=True)
    (git_root / "cmd" / "git.exe").write_text("")
    (git_root / "usr" / "bin").mkdir(parents=True)
    less = git_root / "usr" / "bin" / "less.exe"
    less.write_text("")

    def which(p):
        return str(git_root / "cmd" / "git.exe") if p == "git" else None

    assert resolve_pager("less", which=which, windows=True) == f'"{less}"'
    assert resolve_pager("less -R", which=which, windows=True) == f'"{less}" -R'
    assert resolve_pager("most", which=which, windows=True) is None


def test_table_columns_fit_the_width():
    widths, keep = [5, 3, 4, 10], [False, True, False, False]
    assert table_columns(widths, keep, "fit", None) == [0, 1, 2, 3]       # no terminal
    assert table_columns(widths, keep, None, 10) == [0, 1, 2, 3]          # all
    assert table_columns(widths, keep, "fit", 10) == [0, 1]               # 5 + 2 + 3
    assert table_columns(widths, keep, "fit", 16) == [0, 1, 2]            # + 2 + 4
    assert table_columns(widths, keep, "fit", 2) == [1]                   # the key stays
    assert table_columns(widths, keep, "fit", 9) == [1]     # taken from the left: 0 doesn't fit
    assert table_columns(widths, keep, 2, None) == [0, 1]
    assert table_columns(widths, keep, 0, None) == [1]
    assert table_columns(widths, keep, 9, None) == [0, 1, 2, 3]
