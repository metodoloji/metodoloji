"""E-302: a name set is parsed once per text and the unit index is keyed by the
tree, not by how its root was spelled.

`_names_in` was scanned twice by regex on every ask — 336 asks over 90 distinct
strings in one commit-gate story check on this tree. It now memoises the scan on
the text and copies the set per caller (the mutable-answer rule E-297).
`_story_units` cached a whole-corpus map under `str(root)`, so `"."` and its
absolute path built the same map twice in one frozen read operation; the key is
now `os.path.abspath(str(root))`.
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
import modules.story_quality as sq  # noqa: E402

SAMPLE = """# Quality Record: QR-900 — fixture

| Story | S-901 |
| Story | S-902-title |

Path mention docs/quality/QR-901.md and docs/development/stories/S-903.md
"""


def _project(tmp_path):
    root = tmp_path / "project"
    stories = root / "docs" / "development" / "stories"
    stories.mkdir(parents=True)
    (root / "docs" / "experiments").mkdir()
    for key, slug in (("S-901", "1-901-alpha"), ("S-902", "1-902-beta")):
        (stories / f"{key}.md").write_text(
            f"# Story {key}\n\n- **Story key:** {slug}\n- **Status:** done\n",
            encoding="utf-8")
    return root


def test_names_in_reads_keys_and_path_stems():
    assert sq._names_in(SAMPLE) == {"s-901", "s-902-title", "s-903", "qr-901"}


def test_repeated_asks_answer_the_same():
    assert sq._names_in(SAMPLE) == sq._names_in(SAMPLE)


def test_each_caller_gets_a_fresh_set():
    first = sq._names_in(SAMPLE)
    first.add("mutated-by-caller")
    second = sq._names_in(SAMPLE)
    assert "mutated-by-caller" not in second, second


def test_repeated_asks_scan_the_text_once(monkeypatch):
    original = guard._DECLARED_KEY_RE
    calls = {"n": 0}

    class _Counting:
        def findall(self, *args, **kwargs):
            calls["n"] += 1
            return original.findall(*args, **kwargs)

        def __getattr__(self, name):
            return getattr(original, name)

    monkeypatch.setattr(guard, "_DECLARED_KEY_RE", _Counting())
    text = SAMPLE.replace("S-901", "S-931")
    for _ in range(4):
        sq._names_in(text)
    assert calls["n"] == 1, calls


def test_an_edited_text_answers_with_the_edited_names():
    edited = SAMPLE.replace("S-901", "S-999").replace("QR-901", "QR-999")
    assert sq._names_in(edited) == {"s-999", "s-902-title", "s-903", "qr-999"}
    assert "s-901" not in sq._names_in(edited)


def test_the_names_memo_is_bounded():
    assert sq._names_in_of.cache_info().maxsize == 512


def test_one_batch_builds_units_once_for_both_root_spellings(tmp_path):
    root = _project(tmp_path)
    fr.reset_cache()
    builds = []
    original = sq._build_story_units

    def spy(path):
        builds.append(str(path))
        return original(path)

    sq._build_story_units = spy
    try:
        rel = os.path.relpath(str(root), os.getcwd())
        with fr.batch():
            first = sq._story_units(str(root))
            second = sq._story_units(rel)
            assert first is second
    finally:
        sq._build_story_units = original
    assert len(builds) == 1, builds


def test_outside_a_batch_both_spellings_still_rebuild(tmp_path):
    root = _project(tmp_path)
    fr.reset_cache()
    builds = []
    original = sq._build_story_units

    def spy(path):
        builds.append(str(path))
        return original(path)

    sq._build_story_units = spy
    try:
        rel = os.path.relpath(str(root), os.getcwd())
        sq._story_units(str(root))
        sq._story_units(rel)
    finally:
        sq._build_story_units = original
    assert len(builds) == 2, builds


def test_an_edited_root_spelling_answers_the_same_map(tmp_path):
    root = _project(tmp_path)
    fr.reset_cache()
    rel = os.path.relpath(str(root), os.getcwd())
    with fr.batch():
        abs_units = sq._story_units(str(root))
        rel_units = sq._story_units(rel)
    assert abs_units["unit_of"] == rel_units["unit_of"]
    assert abs_units["unit_ids"] == rel_units["unit_ids"]
    assert abs_units["unit_entry"] == rel_units["unit_entry"]
