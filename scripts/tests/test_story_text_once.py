"""E-307: each story file is read once per frozen batch.

The commit-gate story check read all 16 story files twice in one operation: once
in `_story_units`'s `_build_story_units`, and again in the
`_check_all_stories_quality` loop (95 reads over 79 distinct files on this tree,
2026-12-16). Those readers now use the guard's shared `_chain_text` reader,
which caches path→text per frozen `freshness.batch()`; outside a batch every
ask still stats the file so an edit is seen immediately.
"""

from __future__ import annotations

import os
import pathlib
import sys

import pytest

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
ENGINE = PLUGIN / "hooks" / "engine"

if str(ENGINE) not in sys.path:
    sys.path.insert(0, str(ENGINE))

import modules.freshness as fr  # noqa: E402
import modules.guard as guard  # noqa: E402
import modules.story_quality as sq  # noqa: E402

STORY = """# Story S-{num}: fixture

- **Status:** in-progress
- **Story key:** 1-{num}-fixture

## Acceptance Criteria

- [AC-001] **Given** a fixture **When** it runs **Then** it passes
  - Experiment: E-910
  - Type: agent-verifiable
  - Measured: false
  - Verify: test
"""


def _fixture(tmp_path, count=2):
    stories = tmp_path / "docs" / "development" / "stories"
    stories.mkdir(parents=True)
    (tmp_path / "docs" / "experiments").mkdir(parents=True)
    targets = []
    for num in range(1, count + 1):
        target = stories / f"S-{num:03d}.md"
        target.write_text(STORY.format(num=num), encoding="utf-8")
        targets.append(target)
    return targets


def _count_reads(monkeypatch, fn):
    original = pathlib.Path.read_text
    reads: list[str] = []

    def counting(path, *args, **kwargs):
        reads.append(os.path.abspath(str(path)))
        return original(path, *args, **kwargs)

    monkeypatch.setattr(pathlib.Path, "read_text", counting)
    try:
        answer = fn()
    finally:
        monkeypatch.setattr(pathlib.Path, "read_text", original)
    return answer, reads


def test_build_story_units_reads_each_story_once(tmp_path, monkeypatch):
    targets = _fixture(tmp_path)
    fr.reset_cache()
    with fr.batch():
        units, reads = _count_reads(
            monkeypatch, lambda: sq._story_units(str(tmp_path)))
    assert len(units["entries"]) == 2
    assert len(reads) == 2
    assert len(set(reads)) == 2


def test_unit_text_is_the_shared_readers_text(tmp_path, monkeypatch):
    targets = _fixture(tmp_path)
    fr.reset_cache()
    with fr.batch():
        sq._story_units(str(tmp_path))
        text, extra = _count_reads(
            monkeypatch, lambda: guard._chain_text(targets[0]))
    assert extra == []
    assert text == targets[0].read_text(encoding="utf-8")


def test_story_paths_for_keys_reuses_the_batch_text(tmp_path, monkeypatch):
    targets = _fixture(tmp_path)
    fr.reset_cache()
    with fr.batch():
        sq._story_units(str(tmp_path))
        paths, extra = _count_reads(
            monkeypatch,
            lambda: sq._story_paths_for_keys(
                str(tmp_path), ["1-1-fixture", "1-2-fixture"]))
    assert paths == {
        "1-1-fixture": "docs/development/stories/S-001.md",
        "1-2-fixture": "docs/development/stories/S-002.md",
    }
    assert extra == []


def test_an_edit_between_batches_is_seen(tmp_path):
    targets = _fixture(tmp_path, 1)
    fr.reset_cache()
    with fr.batch():
        before = sq._story_units(str(tmp_path))["entries"][0][1]
    targets[0].write_text(
        STORY.format(num=1) + "\n- **Note:** edited between batches\n",
        encoding="utf-8")
    with fr.batch():
        after = sq._story_units(str(tmp_path))["entries"][0][1]
    assert "edited between batches" not in before
    assert "edited between batches" in after


def test_an_empty_story_is_read_once(tmp_path, monkeypatch):
    stories = tmp_path / "docs" / "development" / "stories"
    stories.mkdir(parents=True)
    target = stories / "S-001.md"
    target.write_text("", encoding="utf-8")
    fr.reset_cache()
    with fr.batch():
        first, reads_first = _count_reads(
            monkeypatch, lambda: guard._chain_text(target))
        second, reads_second = _count_reads(
            monkeypatch, lambda: guard._chain_text(target))
    assert first == "" and second == ""
    assert len(reads_first) == 1
    assert reads_second == []


def test_a_missing_story_path_still_raises(tmp_path):
    target = tmp_path / "missing.md"
    fr.reset_cache()
    with fr.batch():
        with pytest.raises(OSError):
            guard._chain_text(target)


def test_the_live_story_check_reads_no_file_twice(monkeypatch):
    fr.reset_cache()
    rel_root = os.path.relpath(str(PLUGIN), os.getcwd())
    result, reads = _count_reads(
        monkeypatch,
        lambda: guard._check_all_stories_quality(
            rel_root, "probe blocked", changed_paths=None))
    assert result.get("decision") == "allow", result
    assert len(reads) == len(set(reads)), (
        f"{len(reads)} reads over {len(set(reads))} distinct files")
