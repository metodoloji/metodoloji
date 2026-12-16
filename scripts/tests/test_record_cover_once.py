"""E-308: a record's cover names are assembled once per (text, filename).

`_record_covers_story` asks whether a record covers a story, and the chain gate
asks it once per (story, record) pair — 136 asks over 16 records in one
commit-gate check on this tree (2026-12-16). The declaration, heading and
filename scans were memoised, but their union was rebuilt and copied on every
story; `_record_cover_names(text, path_name)` now freezes that assembly per
record identity.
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

SAMPLE = """# Quality Record: QR-990

- **Owner:** bench
- **Story:** S-901

A body sentence mentioning S-902 is a mention, not a declaration.
"""


def test_a_second_story_for_one_record_adds_no_name_scan(monkeypatch):
    text = SAMPLE.replace("QR-990", "QR-991").replace("S-901", "S-911")
    path = pathlib.Path("QR-991.md")
    original = guard._names_in
    calls = {"n": 0}

    def counting(*args, **kwargs):
        calls["n"] += 1
        return original(*args, **kwargs)

    monkeypatch.setattr(guard, "_names_in", counting)
    assert sq._record_covers_story(text, path, "s-911", "s-911") is True
    assert calls["n"] > 0
    calls["n"] = 0
    assert sq._record_covers_story(text, path, "s-999", "s-999") is False
    assert calls["n"] == 0


def test_an_edited_text_is_a_new_key():
    text = SAMPLE.replace("S-901", "S-921")
    path = pathlib.Path("QR-921.md")
    assert sq._record_covers_story(text, path, "s-921", "s-921") is True
    edited = text.replace("- **Story:** S-921", "- **Story:** S-922")
    assert sq._record_covers_story(edited, path, "s-921", "s-921") is False
    assert sq._record_covers_story(edited, path, "s-922", "s-922") is True


def test_the_filename_is_part_of_the_key():
    text = "# Quality Record: QR-930\n\nNo declaration here.\n"
    assert sq._record_covers_story(
        text, pathlib.Path("S-931.md"), "s-931", "s-931") is True
    assert sq._record_covers_story(
        text, pathlib.Path("S-932.md"), "s-931", "s-931") is False


def test_a_declaration_covers_but_a_body_mention_does_not():
    path = pathlib.Path("QR-901.md")
    assert sq._record_covers_story(SAMPLE, path, "s-901", "s-901") is True
    assert sq._record_covers_story(SAMPLE, path, "s-902", "s-902") is False


def test_a_bare_id_covers_the_slug_stem():
    text = "# Quality Record: QR-940\n\n- **Story:** S-060\n"
    assert sq._record_covers_story(
        text, pathlib.Path("QR-940.md"), "s-060-slug",
        "s-060-scope-guard") is True


def test_cover_names_are_frozen_and_cached():
    text = SAMPLE.replace("QR-990", "QR-950").replace("S-901", "S-951")
    before = sq._record_cover_names.cache_info()
    answer = sq._record_cover_names(text, "QR-950.md")
    again = sq._record_cover_names(text, "QR-950.md")
    after = sq._record_cover_names.cache_info()
    assert isinstance(answer, frozenset)
    assert answer == again
    assert "s-951" in answer
    assert after.misses - before.misses == 1
    assert after.hits - before.hits == 1


def test_public_name_readers_still_hand_out_fresh_sets():
    first = sq._declared_story_names(SAMPLE)
    first.add("mutated-by-the-caller")
    second = sq._declared_story_names(SAMPLE)
    assert "mutated-by-the-caller" not in second
    assert sq._record_covers_story(
        SAMPLE, pathlib.Path("QR-901.md"), "s-901", "s-901") is True


def test_the_live_check_assembles_each_record_once(monkeypatch):
    fr.reset_cache()
    # The memo survives across tests in one session (it is keyed by exact text,
    # so earlier tests' records are still valid hits); measure one check from a
    # clean memo, the state a fresh gate process starts with.
    sq._record_cover_names.cache_clear()
    asks = {"n": 0, "pairs": set()}
    original = guard._record_covers_story

    def counting(text, path, story_key, story_stem):
        asks["n"] += 1
        asks["pairs"].add((text, path.name))
        return original(text, path, story_key, story_stem)

    monkeypatch.setattr(guard, "_record_covers_story", counting)
    before = sq._record_cover_names.cache_info()
    rel_root = os.path.relpath(str(PLUGIN), os.getcwd())
    result = guard._check_all_stories_quality(
        rel_root, "probe blocked", changed_paths=None)
    after = sq._record_cover_names.cache_info()
    assert result.get("decision") == "allow", result
    misses = after.misses - before.misses
    hits = after.hits - before.hits
    assert asks["n"] > len(asks["pairs"]) > 0
    assert misses == len(asks["pairs"])
    assert hits >= asks["n"] - len(asks["pairs"])
