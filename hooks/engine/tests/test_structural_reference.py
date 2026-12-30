"""A structural declaration is a valid AC reference — and it must resolve.

Structural scope was honoured at the write gate but not at the story/commit
gate: the validator demanded `Experiment: E-NNN` on every acceptance criterion,
so a story whose code was declared structural (rather than measured) could not
be recorded as `review` at all. The only way through was to cite an experiment
that had not measured it — a fabricated link, which is exactly what the
methodology exists to prevent.

The fix teaches both dialects (bracket field and bridge table) that STRUCT-NNN
is a reference, and adds the rule the shape alone would miss: the cited
declaration has to exist on disk.
"""

import pathlib
import sys

_HOOKS = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_HOOKS))

from modules.guard import (  # noqa: E402
    _closing_story_structural_reason,
    _dangling_structural_reason,
    _orphan_story_reason,
    _parse_ac_metadata,
    _validate_story_metadata,
)

TABLE = """## Story: S-900 — fixture

| Field | Value |
| --- | --- |
| Status | review |

## Acceptance Criteria

| AC | Status | Experiment | Type | Measured | Verify |
| --- | --- | --- | --- | --- | --- |
| AC-001 | ✅ passed | %s | agent-verifiable | true | build |
| AC-002 | ✅ passed | %s | agent-verifiable | true | test |
"""

BRACKET = """## Story: S-901 — fixture

- **Status:** review

## Acceptance Criteria

- [AC-001] **Given** a shell **When** it builds **Then** it exits 0
  - Experiment: %s
  - Type: agent-verifiable
  - Measured: true
  - Verify: build
"""


def _with_declaration(root, name="STRUCT-001", status="declared",
                      justification="Scaffold only: no path here asserts anything measurable.",
                      scope="src/**", reviewed_by=""):
    d = pathlib.Path(root) / "docs" / "development" / "structural"
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{name}.md").write_text(
        "# Structural Scope\n"
        f"- **Status:** {status}\n"
        f"- **Justification:** {justification}\n"
        f"- **Scope:** {scope}\n"
        f"- **Reviewed-By:** {reviewed_by}\n",
        encoding="utf-8")
    return str(root)


def test_table_dialect_parses_a_structural_reference():
    cells = _parse_ac_metadata(TABLE % ("STRUCT-001", "STRUCT-001"))
    assert [c["experiment"] for c in cells] == ["STRUCT-001", "STRUCT-001"]


def test_bracket_dialect_parses_a_structural_reference():
    cells = _parse_ac_metadata(BRACKET % "STRUCT-001")
    assert cells[0]["experiment"] == "STRUCT-001"
    assert _validate_story_metadata(BRACKET % "STRUCT-001")[0]


def test_a_resolved_declaration_is_not_an_orphan(tmp_path):
    root = _with_declaration(tmp_path)
    content = TABLE % ("STRUCT-001", "STRUCT-001")
    assert _orphan_story_reason(content) == ""
    assert _dangling_structural_reason(content, root) == ""


def test_unpadded_struct_reference_parses_and_resolves(tmp_path):
    root = _with_declaration(tmp_path, name="STRUCT-1")
    content = TABLE % ("STRUCT-1", "STRUCT-1")
    assert [c["experiment"] for c in _parse_ac_metadata(content)] == [
        "STRUCT-1", "STRUCT-1"]
    assert _orphan_story_reason(content) == ""
    assert _dangling_structural_reason(content, root) == ""


def test_a_done_story_needs_a_ratified_declaration(tmp_path):
    root = _with_declaration(tmp_path)
    done = (TABLE % ("STRUCT-001", "STRUCT-001")).replace(
        "| Status | review |", "| Status | done |")
    reason = _closing_story_structural_reason(done, root)
    assert "STRUCT-001" in reason and "declared" in reason and "ratified" in reason, reason
    review = TABLE % ("STRUCT-001", "STRUCT-001")
    assert _closing_story_structural_reason(review, root) == ""


def test_a_missing_declaration_is_refused(tmp_path):
    """Teaching the shape without resolving it would be the same silence again."""
    content = TABLE % ("STRUCT-404", "STRUCT-404")
    assert _orphan_story_reason(content) == ""  # the shape is valid…
    reason = _dangling_structural_reason(content, str(tmp_path))  # …the file is not
    assert "STRUCT-404" in reason and "no declaration exists" in reason


def test_a_declaration_with_an_unknown_status_does_not_back_a_story(tmp_path):
    """Existence is not validity: the write gate ignores this record, so must the story gate."""
    root = _with_declaration(tmp_path, status="maybe")
    reason = _dangling_structural_reason(TABLE % ("STRUCT-001", "STRUCT-001"), root)
    assert "Status 'maybe'" in reason


def test_a_declaration_without_a_reviewable_justification_does_not_back_a_story(tmp_path):
    root = _with_declaration(tmp_path, justification="we needed to move")
    reason = _dangling_structural_reason(TABLE % ("STRUCT-001", "STRUCT-001"), root)
    assert "Justification" in reason and "40" in reason


def test_a_declaration_without_scope_does_not_back_a_story(tmp_path):
    root = _with_declaration(tmp_path, scope="")
    reason = _dangling_structural_reason(TABLE % ("STRUCT-001", "STRUCT-001"), root)
    assert "Scope is empty" in reason


def test_an_ac_with_no_reference_is_still_an_orphan():
    """The structural door must not become a door with no lock."""
    content = TABLE % ("—", "—")
    assert "no experiment reference" in _orphan_story_reason(content)


def test_experiment_references_still_work():
    """Regression: E-NNN keeps its old meaning in both dialects."""
    content = TABLE % ("E-042", "E-042")
    assert [c["experiment"] for c in _parse_ac_metadata(content)] == ["E-042", "E-042"]
    assert _orphan_story_reason(content) == ""


def test_a_ratified_declaration_without_a_qr_does_not_back_a_story(tmp_path):
    root = _with_declaration(tmp_path, status="ratified")
    reason = _dangling_structural_reason(TABLE % ("STRUCT-001", "STRUCT-001"), root)
    assert "Reviewed-By" in reason and "ratified" in reason, reason


def test_a_ratified_declaration_naming_a_non_qr_does_not_back_a_story(tmp_path):
    root = _with_declaration(tmp_path, status="ratified", reviewed_by="approved")
    reason = _dangling_structural_reason(TABLE % ("STRUCT-001", "STRUCT-001"), root)
    assert "QR id" in reason, reason


def test_a_ratified_declaration_with_a_qr_backs_a_story(tmp_path):
    root = _with_declaration(tmp_path, status="ratified", reviewed_by="QR-001")
    quality = pathlib.Path(root) / "docs" / "quality"
    quality.mkdir(parents=True)
    (quality / "QR-001.md").write_text("- **Status:** APPROVED\n", encoding="utf-8")
    reason = _dangling_structural_reason(TABLE % ("STRUCT-001", "STRUCT-001"), root)
    assert reason == ""


def test_a_ratified_declaration_with_a_missing_qr_record_is_refused(tmp_path):
    root = _with_declaration(tmp_path, status="ratified", reviewed_by="QR-001")
    reason = _dangling_structural_reason(TABLE % ("STRUCT-001", "STRUCT-001"), root)
    assert "QR-001" in reason and "no QR record" in reason, reason


def test_a_slugged_declaration_backs_a_story(tmp_path):
    """The write gate honors a slugged declaration; the story gate must too."""
    root = _with_declaration(tmp_path, name="STRUCT-001-scaffold")
    reason = _dangling_structural_reason(TABLE % ("STRUCT-001", "STRUCT-001"), root)
    assert reason == ""


def test_two_declarations_for_one_id_are_ambiguous(tmp_path):
    root = _with_declaration(tmp_path, name="STRUCT-001")
    _with_declaration(tmp_path, name="STRUCT-001-copy")
    reason = _dangling_structural_reason(TABLE % ("STRUCT-001", "STRUCT-001"), root)
    assert "2 declarations" in reason, reason
    assert "STRUCT-001.md" in reason and "STRUCT-001-copy.md" in reason, reason


def test_a_slugged_declaration_is_still_validated(tmp_path):
    root = _with_declaration(tmp_path, name="STRUCT-001-scaffold", status="maybe")
    reason = _dangling_structural_reason(TABLE % ("STRUCT-001", "STRUCT-001"), root)
    assert "Status 'maybe'" in reason, reason


def test_a_wrapped_justification_still_backs_a_story(tmp_path):
    """The story gate reads the same multi-line field as the write gate."""
    root = _with_declaration(
        tmp_path,
        justification="Scaffold only.\n  Manifest and config with no measurable claim; "
                      "the measurable claims live in E-004.")
    reason = _dangling_structural_reason(TABLE % ("STRUCT-001", "STRUCT-001"), root)
    assert reason == ""


def test_a_declaration_claiming_a_bench_does_not_back_a_story(tmp_path):
    """A declaration may never cover scripts/bench/**; that path needs an experiment."""
    root = _with_declaration(tmp_path, scope="scripts/bench/**")
    reason = _dangling_structural_reason(TABLE % ("STRUCT-001", "STRUCT-001"), root)
    assert "scripts/bench/**" in reason and "bench" in reason, reason


def test_a_declaration_covering_benches_via_a_wider_glob_is_refused(tmp_path):
    root = _with_declaration(tmp_path, scope="scripts/**")
    reason = _dangling_structural_reason(TABLE % ("STRUCT-001", "STRUCT-001"), root)
    assert "scripts/**" in reason and "bench" in reason, reason


def test_a_nested_bench_glob_does_not_back_a_story(tmp_path):
    root = _with_declaration(tmp_path, scope="src/**, scripts/bench/foo/**")
    reason = _dangling_structural_reason(TABLE % ("STRUCT-001", "STRUCT-001"), root)
    assert "scripts/bench/foo/**" in reason and "bench" in reason, reason


def test_a_mismatched_heading_id_does_not_back_a_story(tmp_path):
    root = _with_declaration(tmp_path, name="STRUCT-001")
    path = (pathlib.Path(root) / "docs" / "development" / "structural"
            / "STRUCT-001.md")
    path.write_text(path.read_text(encoding="utf-8").replace(
        "# Structural Scope", "# Structural Scope: STRUCT-002 — other"),
        encoding="utf-8")
    reason = _dangling_structural_reason(TABLE % ("STRUCT-001", "STRUCT-001"), root)
    assert "STRUCT-002" in reason and "STRUCT-001" in reason, reason


def test_an_archived_declaration_does_not_back_a_story(tmp_path):
    """The write gate reads the active directory only; a story must match."""
    archive = pathlib.Path(tmp_path) / "docs" / "development" / "structural" / "archive"
    archive.mkdir(parents=True)
    (archive / "STRUCT-001.md").write_text(
        "# Structural Scope\n"
        "- **Status:** declared\n"
        "- **Justification:** Scaffold only: no path here asserts anything measurable.\n"
        "- **Scope:** src/**\n",
        encoding="utf-8")
    reason = _dangling_structural_reason(TABLE % ("STRUCT-001", "STRUCT-001"),
                                         str(tmp_path))
    assert "active directory" in reason and "archived" in reason, reason


def test_active_declaration_wins_over_an_archived_duplicate(tmp_path):
    root = _with_declaration(tmp_path, name="STRUCT-001")
    archive = pathlib.Path(root) / "docs" / "development" / "structural" / "archive"
    archive.mkdir(parents=True)
    (archive / "STRUCT-001.md").write_text("x", encoding="utf-8")
    reason = _dangling_structural_reason(TABLE % ("STRUCT-001", "STRUCT-001"), root)
    assert reason == "", reason
