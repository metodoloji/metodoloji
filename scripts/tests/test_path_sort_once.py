"""E-306: paths are sorted by one parts key, not pairwise Path comparisons.

Three readers sorted Path objects by default comparison: `state._walk_md`'s
record walk, `_iter_story_files`'s story listing, and the two `sorted(...glob)`
loops of `_check_all_stories_quality`. `Path.__lt__` rebuilt and compared the
normalised path parts on every pairwise comparison — 2696 comparisons in one
commit-gate story check on this tree (2026-12-16). One `path_sort_key`
(`path.parts`, the order `PurePath` documents) is computed once per path and
produces the same order.
"""

from __future__ import annotations

import os
import pathlib
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
ENGINE = PLUGIN / "hooks" / "engine"

if str(ENGINE) not in sys.path:
    sys.path.insert(0, str(ENGINE))

import modules.freshness as fr  # noqa: E402
import modules.guard as guard  # noqa: E402
import modules.state as state  # noqa: E402
import modules.story_quality as sq  # noqa: E402


def _count_path_lt(monkeypatch, fn):
    original = pathlib.Path.__lt__
    calls = {"n": 0}

    def counting(path, other):
        calls["n"] += 1
        return original(path, other)

    monkeypatch.setattr(pathlib.Path, "__lt__", counting)
    try:
        answer = fn()
    finally:
        monkeypatch.setattr(pathlib.Path, "__lt__", original)
    return answer, calls["n"]


def _tricky_paths():
    names = ("a/x.md", "a-b/y.md", "a_b/z.md", "a-b.md", "a_b.md",
             "Z.md", "a.md", "docs/a.md")
    return [pathlib.Path("docs") / rel for rel in names]


def test_path_sort_key_returns_the_parts_tuple():
    sample = pathlib.Path("docs") / "a" / "x.md"
    key = state.path_sort_key(sample)
    assert key == sample.parts
    assert isinstance(key, tuple)


def test_sorting_by_the_key_matches_default_path_sort():
    paths = _tricky_paths()
    assert sorted(paths, key=state.path_sort_key) == sorted(paths)


def test_tricky_order_puts_a_dir_before_the_dashed_sibling():
    paths = _tricky_paths()
    ordered = [p.as_posix() for p in sorted(paths, key=state.path_sort_key)]
    assert ordered.index("docs/a/x.md") < ordered.index("docs/a-b.md")


def _odd_fixture(tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "o.md").write_text("o", encoding="utf-8")
    docs = tmp_path / "docs"
    (docs / "sub").mkdir(parents=True)
    for rel in ("a.md", "sub/c.md", "sub/a-b.md", "sub/a_b.md", "Z.md"):
        (docs / rel).write_text(rel, encoding="utf-8")
    (docs / "weird.md").mkdir()
    (docs / "weird.md" / "inner.md").write_text("i", encoding="utf-8")
    (docs / "link").symlink_to(outside)
    (docs / "broken.md").symlink_to(outside / "missing.md")
    return tmp_path


def test_the_walker_keeps_its_rglob_order(tmp_path):
    root = _odd_fixture(tmp_path)
    oracle = sorted((root / "docs").rglob("*.md"))
    mine = state._md_files(root, ("docs",), cache=None)
    assert mine == oracle


def test_the_walker_sorts_with_zero_path_lt_comparisons(tmp_path, monkeypatch):
    root = _odd_fixture(tmp_path)
    fr.reset_cache()
    mine, comparisons = _count_path_lt(
        monkeypatch, lambda: state._md_files(root, ("docs",), cache=None))
    assert len(mine) == len(list((root / "docs").rglob("*.md")))
    assert comparisons == 0, comparisons


def test_the_live_record_walk_equals_the_sorted_rglob_oracle(monkeypatch):
    oracle = sorted(p for rel in state.RECORD_SCAN_ROOTS
                    for p in (pathlib.Path(".") / rel).rglob("*.md"))
    fr.reset_cache()
    mine, comparisons = _count_path_lt(
        monkeypatch,
        lambda: state._md_files(pathlib.Path("."), state.RECORD_SCAN_ROOTS,
                                cache=None))
    assert [os.path.abspath(str(p)) for p in mine] == [
        os.path.abspath(str(p)) for p in oracle]
    assert comparisons == 0, comparisons


def test_iter_story_files_keeps_its_sorted_order(monkeypatch, tmp_path):
    stories = tmp_path / "docs" / "development" / "stories"
    stories.mkdir(parents=True)
    for name in ("S-002.md", "S-001.md", "_draft.md", "S-010.md"):
        (stories / name).write_text("# story\n", encoding="utf-8")
    oracle = sorted(p for p in stories.glob("S-*.md")
                    if not p.name.startswith("_"))
    fr.reset_cache()
    mine, comparisons = _count_path_lt(
        monkeypatch, lambda: list(sq._iter_story_files(str(tmp_path))))
    assert mine == oracle
    assert comparisons == 0, comparisons


def test_the_live_story_check_makes_zero_path_lt_comparisons(monkeypatch):
    fr.reset_cache()
    rel_root = os.path.relpath(str(PLUGIN), os.getcwd())
    result, comparisons = _count_path_lt(
        monkeypatch,
        lambda: guard._check_all_stories_quality(
            rel_root, "probe blocked", changed_paths=None))
    assert result.get("decision") == "allow", result
    assert comparisons == 0, comparisons
