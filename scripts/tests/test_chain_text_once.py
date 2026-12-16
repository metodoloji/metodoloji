"""E-303: a chain record's text is read once per file inside one frozen batch.

`_chain_text` is the chain reader's shared file read. On this tree one
commit-gate story check asks it 470 times over 62 distinct files (2026-12-16);
every ask `stat`ed the file to key the content memo. Inside
`freshness.batch()` the tree is frozen, so the path→text answer is now shared
per batch and keyed by the canonical path. Outside a batch every call still
stats the file, so an edit is seen immediately.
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

RECORD = """## Experiment: E-910 — fixture

- **Status:** completed
- **Decision:** APPROVED — fixture
"""


def _project(tmp_path, content=RECORD, name="E-910.md"):
    exp = tmp_path / "docs" / "experiments"
    exp.mkdir(parents=True)
    target = exp / name
    target.write_text(content, encoding="utf-8")
    return target


def _count_stats(monkeypatch, fn):
    original = pathlib.Path.stat
    calls = {"n": 0}

    def counting(path, *args, **kwargs):
        calls["n"] += 1
        return original(path, *args, **kwargs)

    monkeypatch.setattr(pathlib.Path, "stat", counting)
    try:
        answer = fn()
    finally:
        monkeypatch.setattr(pathlib.Path, "stat", original)
    return answer, calls["n"]


def test_repeated_asks_inside_a_batch_answer_the_same_text(tmp_path):
    target = _project(tmp_path)
    fr.reset_cache()
    with fr.batch():
        first = guard._chain_text(target)
        second = guard._chain_text(target)
    assert first == second
    assert "E-910" in first


def test_four_asks_in_one_batch_stat_the_file_once(tmp_path, monkeypatch):
    target = _project(tmp_path)
    fr.reset_cache()
    with fr.batch():
        answers, stats = _count_stats(
            monkeypatch,
            lambda: [guard._chain_text(target) for _ in range(4)])
    assert len(set(answers)) == 1
    assert stats == 1, stats


def test_relative_and_absolute_spellings_share_one_stat(tmp_path, monkeypatch):
    target = _project(tmp_path)
    fr.reset_cache()
    rel = pathlib.Path(os.path.relpath(str(target), os.getcwd()))
    with fr.batch():
        answers, stats = _count_stats(
            monkeypatch,
            lambda: [guard._chain_text(target), guard._chain_text(rel)])
    assert answers[0] == answers[1]
    assert stats == 1, stats


def test_outside_a_batch_every_ask_stats_the_file(tmp_path, monkeypatch):
    target = _project(tmp_path)
    fr.reset_cache()
    answers, stats = _count_stats(
        monkeypatch,
        lambda: [guard._chain_text(target) for _ in range(4)])
    assert len(set(answers)) == 1
    assert stats == 4, stats


def test_an_edit_outside_a_batch_is_seen_at_once(tmp_path):
    target = _project(tmp_path)
    fr.reset_cache()
    assert "edited fixture" not in guard._chain_text(target)
    target.write_text(RECORD + "\n- **Note:** edited fixture line\n", encoding="utf-8")
    assert "edited fixture" in guard._chain_text(target)


def test_a_new_batch_after_an_edit_sees_the_new_text(tmp_path):
    target = _project(tmp_path)
    fr.reset_cache()
    with fr.batch():
        before = guard._chain_text(target)
    edited = RECORD + "\n- **Note:** an edited fixture line\n"
    target.write_text(edited, encoding="utf-8")
    with fr.batch():
        after = guard._chain_text(target)
    assert "edited fixture" not in before
    assert "edited fixture" in after


def test_the_batch_cache_is_cleared_when_the_batch_closes(tmp_path, monkeypatch):
    target = _project(tmp_path)
    fr.reset_cache()
    with fr.batch():
        first, stats_first = _count_stats(
            monkeypatch, lambda: guard._chain_text(target))
    with fr.batch():
        second, stats_second = _count_stats(
            monkeypatch, lambda: guard._chain_text(target))
    assert first == second == RECORD
    assert stats_first == 1 and stats_second == 1, (stats_first, stats_second)


def test_an_empty_file_is_cached_as_empty_not_missing(tmp_path, monkeypatch):
    target = _project(tmp_path, content="")
    fr.reset_cache()
    with fr.batch():
        answers, stats = _count_stats(
            monkeypatch,
            lambda: [guard._chain_text(target), guard._chain_text(target)])
    assert answers == ["", ""]
    assert stats == 1, stats


def test_a_missing_file_still_raises(tmp_path):
    target = _project(tmp_path)
    target.unlink()
    fr.reset_cache()
    with fr.batch():
        with pytest.raises(OSError):
            guard._chain_text(target)
