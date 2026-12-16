"""E-304: the record walk carries entry type so record_index does not re-stat.

`state._walk_md` walks record homes with `os.scandir`, whose directory entries
already carry the type, but handed bare paths to `record_index`, which asked
`Path.is_file()` again for every markdown candidate (390 calls in one
commit-gate story check on this tree, 2026-12-16). The walk now carries which
entries are files (following symlinks, the same answer `Path.is_file()` gives),
and the record index trusts that classification while keeping the rglob-set
contract of the walk itself.
"""

from __future__ import annotations

import os
import pathlib
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
ENGINE = PLUGIN / "hooks" / "engine"

if str(ENGINE) not in sys.path:
    sys.path.insert(0, str(ENGINE))

from hooks.engine.modules import freshness as fr  # noqa: E402
from hooks.engine.modules import guard, state  # noqa: E402


def _odd_fixture(tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "o.md").write_text("o", encoding="utf-8")
    docs = tmp_path / "docs"
    (docs / "sub").mkdir(parents=True)
    (docs / "a.md").write_text("a", encoding="utf-8")
    (docs / "sub" / "c.md").write_text("c", encoding="utf-8")
    (docs / "weird.md").mkdir()
    (docs / "weird.md" / "inner.md").write_text("i", encoding="utf-8")
    (docs / "link").symlink_to(outside)
    (docs / "broken.md").symlink_to(outside / "missing.md")
    return tmp_path


def _record_fixture(tmp_path):
    exp = tmp_path / "docs" / "experiments"
    exp.mkdir(parents=True)
    for rid in ("E-001", "E-002", "E-003", "E-004"):
        (exp / f"{rid}.md").write_text(f"# {rid}\n", encoding="utf-8")
    (exp / "E-009.md").mkdir()
    (exp / "E-010.md").symlink_to(exp / "missing.md")
    target = exp / "target-file.md"
    target.write_text("# linked\n", encoding="utf-8")
    (exp / "E-011.md").symlink_to(target)
    return tmp_path


def _count_is_file_calls(monkeypatch, fn, callers):
    original = pathlib.Path.is_file
    calls = []

    def counting(path, *args, **kwargs):
        if sys._getframe(1).f_code.co_name in callers:
            calls.append(str(path))
        return original(path, *args, **kwargs)

    monkeypatch.setattr(pathlib.Path, "is_file", counting)
    try:
        answer = fn()
    finally:
        monkeypatch.setattr(pathlib.Path, "is_file", original)
    return answer, calls


def test_the_walker_still_yields_the_rglob_set_exactly(tmp_path):
    root = _odd_fixture(tmp_path)
    oracle = sorted((root / "docs").rglob("*.md"))
    mine = state._md_files(root, ("docs",), cache=None)
    assert mine == oracle
    rels = [str(p.relative_to(root)) for p in mine]
    assert "docs/weird.md" in rels
    assert "docs/broken.md" in rels
    assert not any("link/" in rel for rel in rels)


def test_record_files_reads_files_and_symlinks_not_directories_or_broken_links(tmp_path):
    root = _record_fixture(tmp_path)
    rel = ("docs/experiments",)
    assert [p.name for p in state.record_files(root, "E-001", rel)] == ["E-001.md"]
    assert state.record_files(root, "E-009", rel) == []
    assert state.record_files(root, "E-010", rel) == []
    assert [p.name for p in state.record_files(root, "E-011", rel)] == ["E-011.md"]


def test_the_cached_record_index_classifies_without_is_file(tmp_path, monkeypatch):
    root = _record_fixture(tmp_path)
    fr.reset_cache()
    with fr.batch():
        answer, calls = _count_is_file_calls(
            monkeypatch,
            lambda: [p.name for p in state.record_files(
                root, "E-001", ("docs/experiments",), fr.record_walk_cache())],
            {"record_index"})
    assert answer == ["E-001.md"]
    assert calls == []


def test_uncached_record_files_classifies_without_is_file(tmp_path, monkeypatch):
    root = _record_fixture(tmp_path)
    fr.reset_cache()
    answer, calls = _count_is_file_calls(
        monkeypatch,
        lambda: [p.name for p in state.record_files(
            root, "E-001", ("docs/experiments",))],
        {"record_files"})
    assert answer == ["E-001.md"]
    assert calls == []


def test_a_plain_list_walker_falls_back_to_is_file(tmp_path, monkeypatch):
    root = _record_fixture(tmp_path)
    original = state._walk_md

    def plain_walk(root_arg, rel):
        return list(original(root_arg, rel))

    monkeypatch.setattr(state, "_walk_md", plain_walk)
    fr.reset_cache()
    with fr.batch():
        answer, calls = _count_is_file_calls(
            monkeypatch,
            lambda: [p.name for p in state.record_files(
                root, "E-001", ("docs/experiments",), fr.record_walk_cache())],
            {"record_index"})
    assert answer == ["E-001.md"]
    assert calls, "without walk metadata the index must fall back to is_file"


def test_a_record_written_after_the_batch_is_seen(tmp_path):
    root = _record_fixture(tmp_path)
    fr.reset_cache()
    with fr.batch():
        assert state.record_files(root, "E-050", ("docs/experiments",),
                                  fr.record_walk_cache()) == []
    (root / "docs" / "experiments" / "E-050.md").write_text(
        "# E-050\n", encoding="utf-8")
    with fr.batch():
        found = state.record_files(root, "E-050", ("docs/experiments",),
                                   fr.record_walk_cache())
    assert [p.name for p in found] == ["E-050.md"]


def test_the_cached_index_agrees_with_the_uncached_scan(tmp_path):
    root = _record_fixture(tmp_path)
    (root / "docs" / "experiments" / "E-012-slugged.md").write_text(
        "# slugged\n", encoding="utf-8")
    rel = ("docs/experiments",)
    for rid in ("E-1", "E-009", "E-009.md", "E-11", "E-12", "E-50", ""):
        cold = [str(p) for p in state.record_files(root, rid, rel)]
        fr.reset_cache()
        with fr.batch():
            warm = [str(p) for p in state.record_files(
                root, rid, rel, fr.record_walk_cache())]
        assert warm == cold, rid


def test_empty_and_missing_roots_classify_cleanly(tmp_path):
    (tmp_path / "docs").mkdir()
    fr.reset_cache()
    with fr.batch():
        answer = state.record_files(
            tmp_path, "E-001", ("docs", "missing-root", "other"),
            fr.record_walk_cache())
    assert answer == []


def test_the_live_story_check_makes_no_record_index_is_file_calls(monkeypatch):
    fr.reset_cache()
    rel_root = os.path.relpath(str(PLUGIN), os.getcwd())
    result, calls = _count_is_file_calls(
        monkeypatch,
        lambda: guard._check_all_stories_quality(
            rel_root, "probe blocked", changed_paths=None),
        {"record_index"})
    assert result.get("decision") == "allow", result
    assert calls == []
