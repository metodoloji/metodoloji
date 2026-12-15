"""E-300: one document's derived views are parsed once per text, and the record
homes are walked with scandir instead of pathlib.rglob.

The commit gate's story check asks the same views of the same 16 story files
over and over (64 AC parses, 144 status reads, 288 tier reads, 396 record-title
reads in one check), and walks the record homes with `rglob("*.md")` — 39ms to
list 386 names. The memo key is the text itself, mutable answers are copied per
caller, and the walker yields the rglob set exactly.
"""

from __future__ import annotations

import pathlib
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
ENGINE = PLUGIN / "hooks" / "engine"

if str(ENGINE) not in sys.path:
    sys.path.insert(0, str(ENGINE))

import modules.config as config  # noqa: E402
import modules.guard as guard  # noqa: E402
import modules.state as state  # noqa: E402
import modules.story_quality as sq  # noqa: E402
import modules.story_records as sr  # noqa: E402

SAMPLE = """# Story 1.4: shared view fixture

- **Status:** review
- **Rigor Tier:** 2
- **Story key:** 1-4-shared-view

## Acceptance Criteria

[AC-001] An acceptance criterion
- **Experiment:** E-001
- **Type:** behavior
- **Measured:** true
- **Verify:** unit test
"""


def test_the_ac_parse_returns_a_fresh_list_and_dicts_per_caller():
    first = sr._parse_ac_metadata(SAMPLE)
    assert first and first[0]["id"] == "AC-001"
    first.append({"id": "AC-999"})
    first[0]["id"] = "AC-MUTATED"
    again = sr._parse_ac_metadata(SAMPLE)
    assert [a["id"] for a in again] == ["AC-001"], again


def test_guard_hands_out_the_same_parse():
    assert guard._parse_ac_metadata is sr._parse_ac_metadata
    assert [a["id"] for a in guard._parse_ac_metadata(SAMPLE)] == ["AC-001"]


def test_an_edited_text_is_a_different_memo_key():
    edited = SAMPLE.replace("- **Status:** review", "- **Status:** done")
    assert config.story_status(SAMPLE) == "review"
    assert config.story_status(edited) == "done"
    tiered = SAMPLE.replace("**Rigor Tier:** 2", "**Rigor Tier:** 1")
    assert config.story_rigor_tier(SAMPLE) == 2
    assert config.story_rigor_tier(tiered) == 1
    assert sq._first_heading(SAMPLE) == "# Story 1.4: shared view fixture"
    assert sq._first_heading("no heading here") == ""
    assert guard._is_methodology_record(SAMPLE) is False
    assert guard._is_methodology_record("# Methodology Record: E-001\n") is True


def _odd_fixture(tmp_path):
    root = tmp_path / "root"
    outside = tmp_path / "outside"
    docs = root / "docs"
    docs.mkdir(parents=True)
    outside.mkdir()
    (docs / "a.md").write_text("x", encoding="utf-8")
    (docs / "sub").mkdir()
    (docs / "sub" / "b.md").write_text("y", encoding="utf-8")
    (docs / "sub" / "notmd.txt").write_text("z", encoding="utf-8")
    (docs / ".hidden").mkdir()
    (docs / ".hidden" / "c.md").write_text("h", encoding="utf-8")
    (docs / "weird.md").mkdir()
    (docs / "weird.md" / "inner.md").write_text("i", encoding="utf-8")
    (outside / "o.md").write_text("o", encoding="utf-8")
    (docs / "link").symlink_to(outside)
    (docs / "broken.md").symlink_to(outside / "missing.md")
    return root


def test_the_walker_yields_the_rglob_set_exactly(tmp_path):
    root = _odd_fixture(tmp_path)
    roots = ("docs", "missing-root")
    oracle = sorted(p for rel in roots for p in (root / rel).rglob("*.md"))
    mine = state._md_files(root, roots, cache=None)
    assert mine == oracle
    rels = [str(p.relative_to(root)) for p in mine]
    assert "docs/.hidden/c.md" in rels
    assert "docs/weird.md" in rels
    assert "docs/weird.md/inner.md" in rels
    assert "docs/broken.md" in rels
    assert not any("link/" in r for r in rels), "a symlinked dir must not be followed"


def test_the_walker_matches_rglob_on_the_live_record_homes():
    oracle = sorted(p for rel in state.RECORD_SCAN_ROOTS
                    for p in (PLUGIN / rel).rglob("*.md"))
    mine = state._md_files(PLUGIN, state.RECORD_SCAN_ROOTS, cache=None)
    assert mine == oracle


def test_the_walker_without_a_cache_sees_a_new_file(tmp_path):
    root = tmp_path / "repo"
    (root / "docs").mkdir(parents=True)
    (root / "docs" / "a.md").write_text("a", encoding="utf-8")
    assert len(state._md_files(root, ("docs",), cache=None)) == 1
    (root / "docs" / "b.md").write_text("b", encoding="utf-8")
    assert len(state._md_files(root, ("docs",), cache=None)) == 2


def test_the_record_scan_files_uses_the_same_walk():
    mine = state.record_scan_files(PLUGIN)
    oracle = sorted(p for rel in state.RECORD_SCAN_ROOTS
                    for p in (PLUGIN / rel).rglob("*.md"))
    assert mine == oracle
