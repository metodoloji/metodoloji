"""E-295: a probe reads a command's question, not its slots.

Two benches watched the freshness prefetch by spying on `fr._git` and asked
"which commit, which pathspec?" of the captured argv. Both answered
positionally (`args[2]`, `args[4:]`), so adding `--no-renames` (E-294) moved
every slot and both went RED on a healthy tree. These tests hold the rule that
replaced them: the question is derived from the tokens.
"""

from __future__ import annotations

import ast
import pathlib
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
BENCH = PLUGIN / "scripts" / "bench"

if str(BENCH) not in sys.path:
    sys.path.insert(0, str(BENCH))

import _prefetch_args as args_reader  # noqa: E402

WATCHERS = ("bench_freshness_row_prefetch.py", "bench_freshness_commit_grouping.py")


def test_a_flag_before_the_range_does_not_move_the_commit():
    bare = ("diff", "--name-only", "abc123..HEAD")
    flagged = ("diff", "--no-renames", "--name-only", "abc123..HEAD")
    assert args_reader.diff_commit(bare) == "abc123"
    assert args_reader.diff_commit(flagged) == "abc123"
    assert args_reader.diff_key(bare) == args_reader.diff_key(flagged)


def test_a_flag_before_the_pathspec_does_not_move_it():
    flagged = ("diff", "--no-renames", "--name-only", "abc123..HEAD", "--", "src")
    assert args_reader.diff_pathspec(flagged) == ("src",)
    assert args_reader.diff_key(flagged) == ("abc123", ("src",))


def test_no_separator_is_the_whole_tree():
    assert args_reader.diff_pathspec(("diff", "--name-only", "abc123..HEAD")) == ()


def test_several_paths_keep_their_order():
    argv = ("diff", "--name-only", "abc123..HEAD", "--", "src", "docs")
    assert args_reader.diff_pathspec(argv) == ("src", "docs")


def test_an_argv_naming_no_range_answers_nothing():
    assert args_reader.diff_commit(("diff", "--name-only")) == ""
    assert args_reader.diff_key(("diff",)) == ("", ())


def _slot_arithmetic(path: pathlib.Path) -> bool:
    """True when the module reads `args[N]` for N >= 2 (the defect's shape)."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Subscript) and isinstance(node.value, ast.Name):
            if node.value.id != "args":
                continue
            index = node.slice
            if isinstance(index, ast.Constant) and isinstance(index.value, int) \
                    and index.value >= 2:
                return True
    return False


def test_both_watchers_read_through_the_one_owner():
    for name in WATCHERS:
        path = BENCH / name
        assert path.is_file(), name
        text = path.read_text(encoding="utf-8")
        assert "_prefetch_args" in text, f"{name} re-derives the argv reading"
        assert not _slot_arithmetic(path), f"{name} still reads a slot positionally"
