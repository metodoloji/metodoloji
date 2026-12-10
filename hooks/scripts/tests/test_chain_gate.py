"""Tests for hooks/scripts/chain-gate.py — record resolution by id.

The gate resolves the records a run cites (experiment, IR, SP, story). It used
to build `<id>.md` literally, so a title-slug record the inventory accepts
(`E-056-gate-heading-guard.md`) and a differently padded spelling (`SP-9` vs
`SP-009.md`) both read as "record not found" — the gate then failed a chain
whose record was on disk.
"""

import importlib.util
from pathlib import Path

PLUGIN = Path(__file__).resolve().parents[3]
SCRIPT = PLUGIN / "hooks" / "scripts" / "chain-gate.py"

_spec = importlib.util.spec_from_file_location("chain_gate", SCRIPT)
chain_gate = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(chain_gate)


def test_record_resolves_a_slug_named_experiment(tmp_path):
    exp = tmp_path / "docs" / "experiments"
    exp.mkdir(parents=True)
    rec = exp / "E-056-gate-heading-guard.md"
    rec.write_text("# E-056", encoding="utf-8")
    assert chain_gate._record(tmp_path, "experiment", "E-056") == rec


def test_record_resolves_a_differently_padded_sprint(tmp_path):
    dev = tmp_path / "docs" / "development"
    dev.mkdir(parents=True)
    rec = dev / "SP-009.md"
    rec.write_text("# SP-009", encoding="utf-8")
    assert chain_gate._record(tmp_path, "sp", "SP-9") == rec


def test_record_resolves_a_slug_named_story(tmp_path):
    stories = tmp_path / "docs" / "development" / "stories"
    stories.mkdir(parents=True)
    rec = stories / "S-005-audit-trail.md"
    rec.write_text("# S-005", encoding="utf-8")
    assert chain_gate._record(tmp_path, "story", "S-005") == rec


def test_record_does_not_ground_a_neighbouring_id(tmp_path):
    """A shared prefix is not the same record: E-001 vs E-010.md."""
    exp = tmp_path / "docs" / "experiments"
    exp.mkdir(parents=True)
    (exp / "E-010.md").write_text("# E-010", encoding="utf-8")
    assert chain_gate._record(tmp_path, "experiment", "E-001") is None


def test_record_refuses_an_ambiguous_id(tmp_path):
    """Two files for one id are an ambiguous anchor, not a resolution."""
    exp = tmp_path / "docs" / "experiments"
    exp.mkdir(parents=True)
    (exp / "E-001.md").write_text("# E-001", encoding="utf-8")
    (exp / "E-001-copy.md").write_text("# E-001 again", encoding="utf-8")
    assert chain_gate._record(tmp_path, "experiment", "E-001") is None


def test_record_resolves_a_story_filed_under_an_archive(tmp_path):
    """A home is a tree: `stories/archive/S-004.md` is the story, not absence.

    The lookup globbed one level, so a run whose story had been archived failed
    its first gate with "no story record" while the file was on disk.
    """
    archive = tmp_path / "docs" / "development" / "stories" / "archive"
    archive.mkdir(parents=True)
    rec = archive / "S-004-done.md"
    rec.write_text("# S-004", encoding="utf-8")
    assert chain_gate._record(tmp_path, "story", "S-004") == rec


def test_story_identity_resolves_a_story_moved_to_an_archive(tmp_path, monkeypatch):
    archive = tmp_path / "docs" / "development" / "stories" / "archive"
    archive.mkdir(parents=True)
    rec = archive / "S-004-done.md"
    rec.write_text("# S-004", encoding="utf-8")
    monkeypatch.setattr(chain_gate, "_SLUG", "S-004")
    assert chain_gate._story(tmp_path) == rec


def test_record_ignores_a_filename_the_gate_calls_a_note(tmp_path):
    """A lowercase stem is not a record under the filename grammar."""
    exp = tmp_path / "docs" / "experiments"
    exp.mkdir(parents=True)
    (exp / "e-056.md").write_text("# note", encoding="utf-8")
    assert chain_gate._record(tmp_path, "experiment", "E-056") is None


def _qr_story(tmp_path, body, *, name="QR-032.md", story_key="S-045"):
    stories = tmp_path / "docs" / "development" / "stories"
    stories.mkdir(parents=True, exist_ok=True)
    qr_dir = tmp_path / "docs" / "quality"
    qr_dir.mkdir(parents=True, exist_ok=True)
    story = stories / f"{story_key}.md"
    story.write_text(f"# Story: {story_key}\n- **Status:** done\n",
                     encoding="utf-8")
    (qr_dir / name).write_text(body, encoding="utf-8")
    return story


def test_qr_for_story_reads_the_table_row_create_qr_record_writes(tmp_path):
    """`create-qr-record.py` writes `| Story | S-045 |`; reading only the bullet
    made every generator-born QR invisible and blocked quality-review."""
    story = _qr_story(
        tmp_path,
        "# Quality Record: QR-032\n\n| Field | Value |\n|------|-------|\n"
        "| Story | S-045 |\n| Status | APPROVED |\n")
    assert chain_gate._qr_for_story(tmp_path, story) == \
        tmp_path / "docs" / "quality" / "QR-032.md"


def test_qr_for_story_reads_the_template_bullet(tmp_path):
    story = _qr_story(
        tmp_path,
        "# Quality Review: QR-032 — probe\n\n- **Date:** 2026-12-08\n"
        "- **Status:** APPROVED\n- **Story:** S-045\n")
    assert chain_gate._qr_for_story(tmp_path, story) is not None


def test_qr_for_story_ignores_a_qr_that_declares_someone_else(tmp_path):
    """Coverage is identity, not proximity: an unrelated QR is not a record."""
    story = _qr_story(
        tmp_path,
        "# Quality Record: QR-032\n\n| Field | Value |\n|------|-------|\n"
        "| Story | S-999 |\n| Status | APPROVED |\n")
    assert chain_gate._qr_for_story(tmp_path, story) is None


def test_qr_for_story_covers_the_native_and_its_generated_record(tmp_path):
    """A native and the record mirroring it are one unit (E-032)."""
    story = _qr_story(
        tmp_path,
        "# Quality Record: QR-032\n\n| Field | Value |\n|------|-------|\n"
        "| Story | S-046 |\n| Status | APPROVED |\n")
    record = tmp_path / "docs" / "development" / "stories" / "S-046.md"
    record.write_text(
        "# Methodology Record: S-046\n\n| Field | Value |\n|------|-------|\n"
        "| Status | done |\n"
        "| Native Story | docs/development/stories/S-045.md |\n",
        encoding="utf-8")
    assert chain_gate._qr_for_story(tmp_path, story) is not None
    assert chain_gate._qr_for_story(tmp_path, record) is not None


def _pr_project(tmp_path, pr_body, *, story_key="S-045", story_extra=""):
    stories = tmp_path / "docs" / "development" / "stories"
    stories.mkdir(parents=True)
    story = stories / f"{story_key}.md"
    story.write_text(
        f"# Story: {story_key}\n- **Status:** done\n- **Rigor Tier:** 3\n"
        + story_extra, encoding="utf-8")
    dev = tmp_path / "docs" / "development"
    (dev / "PR-001.md").write_text(pr_body, encoding="utf-8")
    return story


def _pr_covers(tmp_path, story):
    from hooks.engine.modules import story_quality
    aliases = story_quality._unit_declaration_aliases(
        str(tmp_path), (story).read_text(encoding="utf-8"),
        story.relative_to(tmp_path).as_posix())
    dev = tmp_path / "docs" / "development"
    return any(
        story_quality._record_covers_story(
            (dev / f"PR-{n:03d}.md").read_text(encoding="utf-8"),
            dev / f"PR-{n:03d}.md", alias, alias)
        for alias in aliases for n in (1,))


def test_pr_gate_reads_the_native_story_key_declaration(tmp_path):
    """A PR may declare the native `Story key`; the unit is covered by it."""
    story = _pr_project(
        tmp_path,
        "# Production Readiness: PR-001\n\n"
        "- **Stories:** 3-1-native-slug\n- **Status:** APPROVED\n",
        story_extra="- **Story key:** 3-1-native-slug\n")
    assert _pr_covers(tmp_path, story)


def test_pr_gate_ignores_a_range_printed_in_a_status_table(tmp_path):
    """A prose range is a mention; only a declaration covers a story."""
    story = _pr_project(
        tmp_path,
        "# Production Readiness: PR-001\n\n"
        "- **Stories:** S-999\n"
        "| **Epic 1** | 1-1 … 1-6 (S-045…S-050) | APPROVED |\n")
    assert not _pr_covers(tmp_path, story)


def test_pr_gate_accepts_a_declaration_inside_the_stories_list(tmp_path):
    story = _pr_project(
        tmp_path,
        "# Production Readiness: PR-001\n\n"
        "- **Stories:** S-999, S-045\n")
    assert _pr_covers(tmp_path, story)


def _run_pr_gate(tmp_path, monkeypatch, story_key="S-045"):
    """Run `_gate_pr` with the schema check stubbed — the coverage answer is ours."""
    seen = []
    monkeypatch.setattr(chain_gate, "_SLUG", story_key)
    monkeypatch.setattr(chain_gate, "_check",
                        lambda root, kind, paths: (seen.extend(paths), 0)[1])
    rc = chain_gate._gate_pr(tmp_path)
    return rc, seen


def test_production_readiness_passes_on_a_native_key_declaration(
        tmp_path, monkeypatch):
    _pr_project(
        tmp_path,
        "# Production Readiness: PR-001\n\n"
        "- **Stories:** 3-1-native-slug\n- **Status:** APPROVED\n",
        story_extra="- **Story key:** 3-1-native-slug\n")
    rc, seen = _run_pr_gate(tmp_path, monkeypatch)
    assert rc == 0 and seen == [tmp_path / "docs" / "development" / "PR-001.md"]


def test_production_readiness_refuses_a_prose_range(tmp_path, monkeypatch):
    """`S-045…S-050` in a status table is a mention, not a declaration."""
    _pr_project(
        tmp_path,
        "# Production Readiness: PR-001\n\n"
        "- **Stories:** S-999\n"
        "| **Epic 1** | 1-1 … 1-6 (S-045…S-050) | APPROVED |\n")
    rc, seen = _run_pr_gate(tmp_path, monkeypatch)
    assert rc == 1 and seen == []


def _re_review_project(tmp_path, *, second_status, previous=True):
    """A story with a REJECTED review and a later one, as live records are filed."""
    stories = tmp_path / "docs" / "development" / "stories"
    stories.mkdir(parents=True)
    (tmp_path / "docs" / "quality").mkdir(parents=True)
    (stories / "S-045.md").write_text(
        "# Story: S-045\n- **Status:** done\n- **Rigor Tier:** 3\n",
        encoding="utf-8")
    (tmp_path / "docs" / "quality" / "QR-014.md").write_text(
        "# Quality Record: QR-014\n\n- **Status:** REJECTED\n"
        "- **Story:** S-045\n", encoding="utf-8")
    previous_line = "- **Previous:** QR-014 (REJECTED)\n" if previous else ""
    (tmp_path / "docs" / "quality" / "QR-015.md").write_text(
        "# Quality Record: QR-015\n\n" + previous_line
        + f"- **Status:** {second_status}\n- **Story:** S-045\n",
        encoding="utf-8")


def test_qr_for_story_reads_the_operative_re_review(tmp_path):
    """A rejected review is not final: the re-review that names it supersedes it.

    Live pairs QR-014/QR-015 (S-014) and QR-016/QR-017 (S-015): the first-match
    rule reported the superseded REJECTED verdict and denied a story whose
    operative review approved it.
    """
    _re_review_project(tmp_path, second_status="APPROVED")
    story = tmp_path / "docs" / "development" / "stories" / "S-045.md"
    assert chain_gate._qr_for_story(tmp_path, story).name == "QR-015.md"


def test_qr_for_story_keeps_a_regression_red(tmp_path):
    """The control: an operative REJECTED verdict still denies, named honestly."""
    _re_review_project(tmp_path, second_status="REJECTED")
    story = tmp_path / "docs" / "development" / "stories" / "S-045.md"
    assert chain_gate._qr_for_story(tmp_path, story).name == "QR-015.md"


def test_qr_for_story_supersede_needs_the_previous_declaration(tmp_path):
    """Two records with no declared order are both operative; approval wins."""
    _re_review_project(tmp_path, second_status="APPROVED", previous=False)
    story = tmp_path / "docs" / "development" / "stories" / "S-045.md"
    assert chain_gate._qr_for_story(tmp_path, story).name == "QR-015.md"


def test_quality_review_accepts_a_lowercase_verdict(tmp_path, monkeypatch):
    """`approved` and `APPROVED` are one status (measured live: QR-018).

    The stage read the raw value and denied a reviewed story as "Status
    'approved'", while the coherence gate skipped the same record as
    unapproved — one spelling, two wrong answers.
    """
    stories = tmp_path / "docs" / "development" / "stories"
    stories.mkdir(parents=True)
    (tmp_path / "docs" / "quality").mkdir(parents=True)
    (stories / "S-045.md").write_text(
        "# Story: S-045\n- **Status:** done\n- **Rigor Tier:** 3\n", encoding="utf-8")
    (tmp_path / "docs" / "quality" / "QR-032.md").write_text(
        "# Quality Record: QR-032\n\n- **Status:** approved\n"
        "- **Story:** S-045\n", encoding="utf-8")
    monkeypatch.setattr(chain_gate, "_SLUG", "S-045")
    assert chain_gate._gate_qr(tmp_path) == 0


def test_quality_review_names_the_dod_item_the_qr_never_evidenced(tmp_path, monkeypatch, capsys):
    """An APPROVED QR that stops short of the story's DoD is not a pass.

    Measured live on cloud-mail S-025: story declares DoD-001..006, QR-022
    records 001..004, status done — the stage printed "APPROVED and its table
    is coherent" because nothing compared the two item sets.
    """
    stories = tmp_path / "docs" / "development" / "stories"
    stories.mkdir(parents=True)
    (tmp_path / "docs" / "quality").mkdir(parents=True)
    (stories / "S-045.md").write_text(
        "# Story: S-045\n\n- **Status:** done\n\n"
        "## Definition of Done\n\n"
        "- [x] DoD-001: first\n  - Verify: `pytest -q`\n"
        "- [x] DoD-002: second\n  - Verify: `pytest -q`\n\n"
        "## Quality Record (QR)\n\n"
        "| DoD Item | Status | Evidence | Date |\n"
        "|----------|--------|----------|------|\n"
        "| DoD-001 | ✅ passed | pytest | 2026-12-05 |\n"
        "| DoD-002 | ✅ passed | pytest | 2026-12-05 |\n\n"
        "### QR Summary\n- **QR Record Path**: docs/quality/QR-032.md\n",
        encoding="utf-8")
    (tmp_path / "docs" / "quality" / "QR-032.md").write_text(
        "# Quality Record: QR-032\n\n- **Status:** APPROVED\n"
        "- **Story:** S-045\n\n"
        "| DoD Item | Status | Evidence | Date |\n"
        "|----------|--------|----------|------|\n"
        "| DoD-001 | ✅ passed | pytest | 2026-12-05 |\n", encoding="utf-8")
    monkeypatch.setattr(chain_gate, "_SLUG", "S-045")
    assert chain_gate._gate_qr(tmp_path) == 1
    out = capsys.readouterr().out
    assert "DoD-002" in out and "QR-032.md" in out


def test_story_stage_reads_the_story_status_not_a_nested_record_verdict(tmp_path, monkeypatch):
    """The stage must ask the engine's reader, not scan for the first bullet.

    Measured live on cloud-mail S-042: the file declares `Status: done` in its
    frontmatter and metadata table, and carries `- **Status:** approved` inside
    its `## Quality Record` section. This stage preferred the bold bullet, so it
    refused a finished story as "Status 'approved'" — while the commit gate,
    reading the frontmatter, called the same file done.
    """
    stories = tmp_path / "docs" / "development" / "stories"
    stories.mkdir(parents=True)
    (tmp_path / "docs" / "quality").mkdir(parents=True)
    (stories / "S-045.md").write_text(
        "---\nStatus: done\n---\n\n"
        "| Field | Value |\n|------|-------|\n| Status | done |\n"
        "| Rigor Tier | 3 |\n\n"
        "## Quality Record\n\n"
        "- **QR Record Path:** docs/quality/QR-032.md\n"
        "- **Status:** approved\n", encoding="utf-8")
    monkeypatch.setattr(chain_gate, "_SLUG", "S-045")
    assert chain_gate._status(stories / "S-045.md") == "done"


def _verdict_record(tmp_path, kind, status):
    dev = tmp_path / "docs" / "development"
    dev.mkdir(parents=True, exist_ok=True)
    rec = dev / f"{kind}-001.md"
    rec.write_text(
        f"# {kind}\n\n- **Date:** 2026-12-08\n- **Status:** {status}\n",
        encoding="utf-8")
    return rec


def test_check_refuses_a_record_that_contradicts_its_stage(tmp_path, capsys):
    """A gate named after a readiness verdict must read that verdict.

    `create-record.py --check` only asks whether the Status word is in the
    schema's vocabulary, so `implementation-readiness` accepted an IR whose
    Status read NOT-READY — a live record exists (cloud-mail IR-003). The gate
    answered "the record parses", never "the record says ready".
    """
    ir = _verdict_record(tmp_path, "IR", "NOT-READY")
    assert chain_gate._check(tmp_path, "ir", [ir]) == 1
    out = capsys.readouterr().out
    assert "NOT-READY" in out and "IR-001.md" in out


def test_check_admits_a_ready_record_and_reports_the_schema(tmp_path):
    ir = _verdict_record(tmp_path, "IR", "READY")
    assert chain_gate._check(tmp_path, "ir", [ir]) == 0


def test_each_gate_reads_its_own_contradiction(tmp_path):
    """Only a status that declares the stage FAILED refuses; drafts pass."""
    assert chain_gate._check(tmp_path, "ir",
                             [_verdict_record(tmp_path, "IR", "BLOCKED")]) == 1
    assert chain_gate._check(tmp_path, "sp",
                             [_verdict_record(tmp_path, "SP", "cancelled")]) == 1
    assert chain_gate._check(tmp_path, "pr",
                             [_verdict_record(tmp_path, "PR", "rolled-back")]) == 1
    # Drafts are the normal state while the run that reads them works.
    assert chain_gate._check(tmp_path, "sp",
                             [_verdict_record(tmp_path, "SP", "planned")]) == 0
    assert chain_gate._check(tmp_path, "pr",
                             [_verdict_record(tmp_path, "PR", "preparing")]) == 0


def test_ir_gate_reads_the_readiness_input_field_not_a_body_mention(
        tmp_path, monkeypatch):
    """The sprint's `Readiness input` FIELD is the declaration; prose is not.

    Live SP-003 writes `Readiness input: IR-004 … supersedes IR-003
    (NOT-READY)`. Reading the first `IR-NNN` in the document gated the run on
    whichever record the prose happened to name first.
    """
    dev = tmp_path / "docs" / "development"
    stories = dev / "stories"
    stories.mkdir(parents=True)
    (stories / "S-045.md").write_text(
        "# Story: S-045\n\n- **Status:** done\n- **Sprint:** SP-001\n",
        encoding="utf-8")
    (dev / "SP-001.md").write_text(
        "# Sprint: SP-001\n\n- **Status:** planned\n"
        "- **Readiness input:** IR-002 — supersedes IR-001 (NOT-READY)\n\n"
        "The older IR-001 review is kept for context.\n", encoding="utf-8")
    (dev / "IR-002.md").write_text(
        "# Implementation Readiness: IR-002\n\n- **Status:** READY\n",
        encoding="utf-8")
    (dev / "IR-001.md").write_text(
        "# Implementation Readiness: IR-001\n\n- **Status:** NOT-READY\n",
        encoding="utf-8")
    seen = []
    monkeypatch.setattr(chain_gate, "_SLUG", "S-045")
    monkeypatch.setattr(chain_gate, "_check",
                        lambda root, kind, paths: (seen.extend(paths), 0)[1])
    assert chain_gate._gate_ir(tmp_path) == 0
    assert [p.name for p in seen] == ["IR-002.md"]


def _done_story_with_review(tmp_path, verdict):
    stories = tmp_path / "docs" / "development" / "stories"
    stories.mkdir(parents=True)
    (tmp_path / "docs" / "quality").mkdir(parents=True)
    (stories / "S-045.md").write_text(
        "# Story: S-045\n- **Status:** done\n- **Rigor Tier:** 1\n"
        "- **Story key:** 4-5-x\n", encoding="utf-8")
    (tmp_path / "docs" / "quality" / "QR-015.md").write_text(
        f"# Quality Record: QR-015\n\n- **Status:** {verdict}\n"
        "- **Story:** S-045\n", encoding="utf-8")


def test_story_stage_refuses_a_done_story_with_a_rejected_qr(tmp_path):
    """The `story` stage and the commit gate used to allow this tree while
    `quality-review` denied it — the chain asked only that a QR EXIST."""
    _done_story_with_review(tmp_path, "REJECTED")
    assert chain_gate.main(["--stage", "story", "--slug", "S-045",
                            "--project-root", str(tmp_path)]) == 1


def test_story_stage_accepts_a_done_story_with_an_approved_qr(tmp_path):
    _done_story_with_review(tmp_path, "APPROVED")
    assert chain_gate.main(["--stage", "story", "--slug", "S-045",
                            "--project-root", str(tmp_path)]) == 0
