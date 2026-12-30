"""Tests for the QR-table coherence gate (SP-020 structural fix).

quality() must deny `git commit` when a done story's embedded QR table still
reads pending while its QR record is APPROVED — the exact rot SP-020
backfilled 24 times. The check is conservative: anything that is not
(unambiguously done + QR section present + pending rows + QR pointer +
readable QR + QR APPROVED) is skipped, never denied.
"""

import sys
import tempfile
from pathlib import Path

import pytest

_HOOKS = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_HOOKS))

from modules import config  # noqa: E402
from modules.guard import _check_qr_table_coherence, quality  # noqa: E402


def _s_record(status="done", qr_table="pending", qr_path="docs/quality/QR-900.md"):
    if qr_table == "pending":
        rows = "| DoD-001 | ⏳ pending | — | — |"
    elif qr_table == "passed":
        rows = "| DoD-001 | ✅ passed | fixture | 2026-09-19 |"
    else:
        rows = ""
    section = ""
    if qr_table != "absent":
        section = (
            "## Quality Record (QR)\n\n"
            "| DoD Item | Status | Evidence | Date |\n"
            "|----------|--------|----------|------|\n"
            f"{rows}\n"
            "### QR Summary\n- **Total DoD Items**: 1\n"
            "- **Passed**: 0\n- **Failed**: 0\n- **Pending**: 1\n"
            f"- **QR Record Path**: {qr_path}\n"
        )
    return (
        "# Methodology Record: S-900\n\n"
        "| Field | Value |\n|------|-------|\n"
        f"| Status | {status} |\n"
        "| Experiment Refs | E-900 (APPROVED) |\n"
        f"{section}"
    )


def _qr_record(status="APPROVED"):
    # `| Story | S-900 |` is the declaration the quality gate reads; the
    # `- **Status:**` field is what the coherence check below binds.
    return (
        "# Quality Record: QR-900\n\n"
        f"- **Status:** {status}\n\n"
        "| Story | S-900 |\n\n"
        "| DoD Item | Status | Evidence | Date |\n"
        "|----------|-------|-------|-------|\n"
        "| DoD-001 | ✅ passed | fixture | 2026-09-19 |\n"
    )


def _root(tmp_path, s_status="done", qr_table="pending", qr_status="APPROVED"):
    root = tmp_path / "proj"
    (root / "docs/development/stories").mkdir(parents=True)
    (root / "docs/development").mkdir(parents=True, exist_ok=True)
    (root / "docs/quality").mkdir(parents=True, exist_ok=True)
    (root / "docs/development/stories/S-900.md").write_text(
        _s_record(s_status, qr_table), encoding="utf-8")
    (root / "docs/quality/QR-900.md").write_text(
        _qr_record(qr_status), encoding="utf-8")
    (root / "docs/development/IR-900.md").write_text(
        "# IR\n- **Status:** READY\n", encoding="utf-8")
    return root


def _commit(root, monkeypatch, mode):
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(root))
    monkeypatch.delenv("OPENHANDS_PROJECT_DIR", raising=False)
    monkeypatch.setattr(config, "hook_gate_mode", lambda key: mode)
    return quality({"tool_name": "terminal",
                    "tool_input": {"command": "git commit -m 'x'"}})


def test_coherent_tree_allows_hard(tmp_path, monkeypatch):
    root = _root(tmp_path, qr_table="passed")
    res = _commit(root, monkeypatch, "hard")
    assert res["decision"] == "allow", res.get("reason", "")


def test_incoherent_tree_denies_hard(tmp_path, monkeypatch):
    root = _root(tmp_path)
    res = _commit(root, monkeypatch, "hard")
    assert res["decision"] == "deny"
    assert "S-900.md" in res["reason"]
    assert "sync-story-qr.py --apply" in res["reason"]


def test_incoherent_tree_warns_soft(tmp_path, monkeypatch):
    root = _root(tmp_path)
    res = _commit(root, monkeypatch, "soft")
    assert res["decision"] == "allow"
    assert any("S-900.md" in w for w in res.get("methodology_warnings", []))


def test_in_progress_not_bound(tmp_path, monkeypatch):
    root = _root(tmp_path, s_status="in-progress")
    res = _commit(root, monkeypatch, "hard")
    assert res["decision"] == "allow", res.get("reason", "")


def test_the_coherence_check_alone_skips_an_unapproved_qr(tmp_path):
    """This check owns table drift, not the verdict: an unapproved record is
    somebody else's question (the chain check, tested below)."""
    root = _root(tmp_path, qr_status="in-review")
    assert _check_qr_table_coherence(str(root), "blocked")["decision"] == "allow"


def test_unapproved_qr_denied_at_commit(tmp_path, monkeypatch):
    """The commit surface used to answer `allow` here.

    `_check_qr_table_coherence` and `_check_qr_coverage` both skip a record
    that is not APPROVED and say "other checks own those cases", but no
    commit-time check owned it: a done story whose operative record read
    `in-review` passed the commit gate while `chain-gate.py quality-review`
    refused the same tree. Measured 2026-12-08: commit allow, quality-review
    rc=1. The chain validator now reads the operative verdict.
    """
    root = _root(tmp_path, qr_status="in-review")
    res = _commit(root, monkeypatch, "hard")
    assert res["decision"] == "deny", res.get("reason", "")
    assert "QR-900.md" in res["reason"]
    assert "in-review" in res["reason"]
    assert "not APPROVED" in res["reason"]


def test_missing_qr_section_skipped(tmp_path, monkeypatch):
    root = _root(tmp_path, qr_table="absent")
    res = _commit(root, monkeypatch, "hard")
    assert res["decision"] == "allow", res.get("reason", "")


def test_direct_function_reports_file():
    # isolated unit check without gate-mode plumbing
    import tempfile as _tf
    td = _tf.TemporaryDirectory()
    r = Path(td.name)
    (r / "docs/development/stories").mkdir(parents=True)
    (r / "docs/quality").mkdir(parents=True)
    (r / "docs/development/stories/S-900.md").write_text(
        _s_record(), encoding="utf-8")
    (r / "docs/quality/QR-900.md").write_text(
        _qr_record(), encoding="utf-8")
    res = _check_qr_table_coherence(str(r), "blocked")
    assert res["decision"] == "deny"
    assert "S-900.md" in res["reason"]
    td.cleanup()


def test_lowercase_approval_still_binds(tmp_path, monkeypatch):
    """A verdict is not its spelling: `approved` is the same status.

    Measured live on QR-018 (`- **Status:** approved`): the commit gate's
    coherence check compared `== "APPROVED"` and silently skipped a done
    story whose embedded table still read pending — the exact rot this gate
    exists to catch.
    """
    root = _root(tmp_path, qr_status="approved")
    res = _commit(root, monkeypatch, "hard")
    assert res["decision"] == "deny", res.get("reason", "")
    assert "S-900.md" in res["reason"]


def test_table_row_status_is_read_too(tmp_path):
    """The bridge schema writes the verdict as `| Status | … |`, not a bullet."""
    from modules.story_quality import _qr_is_approved, _qr_status
    assert _qr_status("| Status | approved |\n") == "approved"
    assert _qr_is_approved("| Status | Approved |\n")
    assert _qr_status("| QR Status | pass |\n") == ""


def test_top_table_row_status_wins_over_later_mechanical_bullets():
    """A bridge verdict row at the top is not overridden by a check bullet."""
    from modules.story_quality import _qr_is_approved, _qr_status
    text = ("# Quality Review: QR-001\n\n| Status | APPROVED |\n\n"
            "## Mechanical Checks\n- **Status:** ✓ PASS\n")
    assert _qr_status(text) == "APPROVED"
    assert _qr_is_approved(text)


def test_top_bullet_status_wins_over_later_table_row():
    from modules.story_quality import _qr_is_approved, _qr_status
    text = ("# Quality Review: QR-001\n\n- **Status:** in-review\n\n"
            "| Status | APPROVED |\n")
    assert _qr_status(text) == "in-review"
    assert not _qr_is_approved(text)


def test_stale_pointer_does_not_hide_the_drift(tmp_path, monkeypatch):
    """The operative QR governs, not the story's stale `QR Record Path`.

    Measured live on cloud-mail S-001: done, embedded table pending, pointer
    still naming the superseded REJECTED QR-001 while QR-002 approved it and
    named QR-001 in `- **Previous:**`. This check read the pointer, saw an
    unapproved record and skipped — the exact drift it exists to catch.
    """
    root = _root(tmp_path)
    # The story points at an older, rejected review …
    story = root / "docs/development/stories/S-900.md"
    story.write_text(
        story.read_text(encoding="utf-8").replace(
            "docs/quality/QR-900.md", "docs/quality/QR-899.md"),
        encoding="utf-8")
    (root / "docs/quality/QR-899.md").write_text(
        "# Quality Record: QR-899\n\n- **Status:** REJECTED\n"
        "- **Story:** S-900\n", encoding="utf-8")
    # … and the operative record supersedes it.
    qr = (root / "docs/quality/QR-900.md").read_text(encoding="utf-8")
    (root / "docs/quality/QR-900.md").write_text(
        qr.replace("- **Status:** APPROVED\n",
                   "- **Status:** APPROVED\n- **Previous:** QR-899 (REJECTED)\n"),
        encoding="utf-8")
    res = _commit(root, monkeypatch, "hard")
    assert res["decision"] == "deny", res.get("reason", "")
    assert "S-900.md" in res["reason"]


# --- an approval must cover the DoD it approves (commit surface) ---

def _coverage_root(tmp_path, *, s_status="done", qr_status="APPROVED",
                   qr_rows="| DoD-001 | ✅ passed | fixture | 2026-12-01 |",
                   story_dod=("- [x] DoD-001: a\n  - Verify: `pytest -q`\n"
                              "- [x] DoD-002: b\n  - Verify: `pytest -q`"),
                   section=True):
    root = tmp_path / "proj"
    (root / "docs/development/stories").mkdir(parents=True)
    (root / "docs/quality").mkdir(parents=True)
    (root / "docs/development").mkdir(parents=True, exist_ok=True)
    qr_section = ""
    if section:
        qr_section = (
            "\n## Quality Record (QR)\n\n"
            "| DoD Item | Status | Evidence | Date |\n"
            "|----------|--------|----------|------|\n"
            "| DoD-001 | ✅ passed | fixture | 2026-12-01 |\n"
            "| DoD-002 | ✅ passed | fixture | 2026-12-01 |\n\n"
            "### QR Summary\n- **QR Record Path**: docs/quality/QR-900.md\n")
    (root / "docs/development/stories/S-900.md").write_text(
        f"# Methodology Record: S-900\n\n| Field | Value |\n|------|-------|\n"
        f"| Status | {s_status} |\n\n## Definition of Done\n\n{story_dod}\n"
        f"{qr_section}", encoding="utf-8")
    (root / "docs/quality/QR-900.md").write_text(
        "# Quality Record: QR-900\n\n- **Status:** " + qr_status + "\n\n"
        "| Story | S-900 |\n\n"
        "| DoD Item | Status | Evidence | Date |\n"
        "|----------|--------|----------|------|\n"
        + qr_rows + "\n", encoding="utf-8")
    (root / "docs/development/IR-900.md").write_text(
        "# IR\n- **Status:** READY\n", encoding="utf-8")
    return root


def test_commit_denies_an_approved_qr_that_skips_a_dod_item(tmp_path, monkeypatch):
    """Both tables coherent, approval still covers less than the story claims.

    Measured live on cloud-mail S-025: story declares DoD-001..006, QR-022
    records 001..004, status done, embedded table coherent. The quality-review
    stage named the gap; the commit gate — the surface that blocks — allowed it.
    """
    from modules.guard import _check_qr_coverage
    root = _coverage_root(tmp_path)
    res = _check_qr_coverage(str(root), "Commit blocked")
    assert res["decision"] == "deny"
    assert "DoD-002" in res["reason"] and "QR-900.md" in res["reason"]


def test_commit_coverage_is_silent_when_the_qr_records_no_items(tmp_path):
    """A prose-only review declares no item set — not an empty claim."""
    from modules.guard import _check_qr_coverage
    root = _coverage_root(tmp_path, qr_rows="")
    (root / "docs/quality/QR-900.md").write_text(
        "# Quality Record: QR-900\n\n- **Status:** APPROVED\n- **Story:** S-900\n\n"
        "Reviewed by reading the diff; no DoD table was kept.\n", encoding="utf-8")
    assert _check_qr_coverage(str(root), "Commit blocked") == {"decision": "allow"}


def test_commit_coverage_waits_for_done(tmp_path):
    from modules.guard import _check_qr_coverage
    root = _coverage_root(tmp_path, s_status="review")
    assert _check_qr_coverage(str(root), "Commit blocked") == {"decision": "allow"}


def test_commit_gate_asks_the_coverage_check(tmp_path, monkeypatch):
    """The commit gate must run it, not only keep the function around."""
    from modules import guard as g
    root = _coverage_root(tmp_path)
    seen = {}
    real = g._check_qr_coverage

    def spy(r, action):
        seen["called"] = (r, action)
        return real(r, action)

    # The earlier commit checks own other policy; this test asks only whether
    # the coverage check is reached and its verdict honoured.
    monkeypatch.setattr(g, "_freshness_chain_row", lambda *a, **k: {"decision": "allow"})
    monkeypatch.setattr(g, "_check_gate_records", lambda *a, **k: {"decision": "allow"})
    monkeypatch.setattr(g, "_check_all_stories_quality", lambda *a, **k: {"decision": "allow"})
    monkeypatch.setattr(g, "_check_qr_table_coherence", lambda *a, **k: {"decision": "allow"})
    monkeypatch.setattr(g, "_check_qr_coverage", spy)
    res = _commit(root, monkeypatch, "hard")
    assert seen.get("called", ("", ""))[1] == "git commit blocked"
    assert res["decision"] == "deny"
    assert "DoD-002" in res["reason"]


# --- a done story needs an APPROVED operative QR, not merely a QR -----------

def test_rejected_operative_qr_denied_at_commit(tmp_path, monkeypatch):
    """The gap the coherence/coverage docstrings left open.

    Both skip a non-APPROVED record and name "other checks" as the owner; no
    commit-time check owned it. A done story whose only record reads REJECTED
    passed the commit gate and the `story` stage while `quality-review` refused
    it. Measured on a minimal project: commit allow, quality-review rc=1.
    """
    root = _root(tmp_path, qr_status="REJECTED")
    res = _commit(root, monkeypatch, "hard")
    assert res["decision"] == "deny", res.get("reason", "")
    assert "REJECTED" in res["reason"]


def test_an_empty_status_field_is_not_a_verdict(tmp_path):
    """A blank `- **Status:**` must not read the next line as its value.

    The old pattern used `\\s*` between the field and the value, and `\\s`
    crosses newlines: an empty Status captured the following heading
    (`## Definition of Done`) — and a bare `APPROVED` on the next line would
    have been read as an approval. Measured 2026-12-08.
    """
    from modules.story_quality import _qr_is_approved, _qr_status
    assert _qr_status("- **Status:**\n\n## Definition of Done\n") == ""
    assert _qr_status("- **Status:**\nAPPROVED\n") == ""
    assert not _qr_is_approved("- **Status:**\nAPPROVED\n")


def test_done_story_with_a_blank_status_is_denied(tmp_path, monkeypatch):
    root = _root(tmp_path, qr_status="")
    res = _commit(root, monkeypatch, "hard")
    assert res["decision"] == "deny", res.get("reason", "")
    assert "no Status field" in res["reason"]


def test_supersede_reads_the_operative_record_not_the_glob_order(tmp_path):
    """cloud-mail S-001's live shape: QR-899 REJECTED, QR-900 APPROVED with
    `Previous: QR-899`. Reading whichever file the glob reached first would
    deny a correctly-approved story."""
    root = _root(tmp_path, qr_status="APPROVED")
    (root / "docs/quality/QR-899.md").write_text(
        "# Quality Record: QR-899\n\n- **Status:** REJECTED\n- **Story:** S-900\n",
        encoding="utf-8")
    story = root / "docs/development/stories/S-900.md"
    story.write_text(story.read_text(encoding="utf-8").replace(
        f"- **Status:** APPROVED\n",
        "- **Status:** APPROVED\n- **Previous:** QR-899 (REJECTED)\n", 1),
        encoding="utf-8")
    from modules.story_quality import _check_qr_approval
    res = _check_qr_approval(str(root), "Commit blocked")
    assert res["decision"] == "allow", res.get("reason", "")


def test_a_re_review_that_rejects_denies_even_if_an_older_review_approved(tmp_path):
    """Supersede points forward: QR-900 APPROVED, QR-901 REJECTED with
    `Previous: QR-900`. The operative verdict is the rejection."""
    root = _root(tmp_path, qr_status="APPROVED")
    (root / "docs/quality/QR-901.md").write_text(
        "# Quality Record: QR-901\n\n- **Status:** REJECTED\n- **Story:** S-900\n"
        "- **Previous:** QR-900 (APPROVED)\n", encoding="utf-8")
    from modules.story_quality import _check_qr_approval
    res = _check_qr_approval(str(root), "Commit blocked")
    assert res["decision"] == "deny", res.get("reason", "")
    assert "QR-901.md" in res["reason"] and "REJECTED" in res["reason"]


def test_a_story_at_review_may_have_a_rejected_qr(tmp_path):
    """`review` is exactly where a rejected review belongs."""
    root = _root(tmp_path, s_status="review", qr_status="REJECTED")
    assert _check_qr_table_coherence(str(root), "blocked")["decision"] == "allow"
    from modules.story_quality import _check_qr_approval
    assert _check_qr_approval(str(root), "Commit blocked")["decision"] == "allow"


def test_engine_and_syncer_read_the_same_verdict():
    """Two readers, one answer — including the empty-status trap.

    `compute_sync_rows` (the syncer) reports `qr_status`, and the engine's
    `_qr_status` reports the same field for the coherence/stage checks. They
    drifted before (`approved` vs `APPROVED`); the empty-field regex bug made
    them disagree again. This pins the matrix.
    """
    import importlib.util
    from pathlib import Path as _Path
    sync_path = _Path(__file__).resolve().parents[3] / "scripts" / "sync-story-qr.py"
    spec = importlib.util.spec_from_file_location("sync_verdict_parity", sync_path)
    sync = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(sync)
    from modules.story_quality import _qr_is_approved, _qr_status
    samples = [
        "- **Status:** APPROVED\n",
        "- **Status:** approved\n",
        "  - **Status:** REJECTED\n",
        "- **Status:**\n\n## Definition of Done\n",
        "- **Status:**\nAPPROVED\n",
        "| Status | APPROVED |\n",
        "| Status | |\n",
        "| Status |\nAPPROVED\n",
        "no status line here\n",
    ]
    for text in samples:
        assert _qr_status(text) == sync._qr_verdict(text), text
        assert _qr_is_approved(text) == sync._qr_approved(text), text


def test_missing_record_is_left_to_the_existence_check(tmp_path):
    """No record at all is Check 1's question; this check must not claim it.

    Otherwise a dangling pointer would be reported as "no Status field", which
    sends the operator looking for a verdict problem in a file that is not
    there.
    """
    from modules.story_quality import _check_qr_approval
    root = _root(tmp_path, qr_status="APPROVED")
    (root / "docs/quality/QR-900.md").unlink()
    assert _check_qr_approval(str(root), "Commit blocked")["decision"] == "allow"
